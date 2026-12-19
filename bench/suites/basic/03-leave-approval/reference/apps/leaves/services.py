"""휴가 신청·결재 (BR-21~BR-28) — 참고 구현."""

from datetime import date

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from apps.core.domain import BusinessRuleViolation
from apps.leaves import domain, selectors
from apps.leaves.models import LeaveBalance, LeaveRequest

ACTIVE = (LeaveRequest.Status.PENDING, LeaveRequest.Status.APPROVED)


def _check_dates(start: date, end: date) -> int:
    if start > end or start.year != end.year:
        raise BusinessRuleViolation("BR-21", "기간이 올바르지 않습니다.")
    days = domain.weekdays(start, end)
    if days < 1:
        raise BusinessRuleViolation("BR-22", "기간에 평일이 없습니다.")
    return days


def apply(applicant, approver, start: date, end: date, reason: str) -> LeaveRequest:
    days = _check_dates(start, end)
    if approver.pk == applicant.pk or not approver.is_staff:
        raise BusinessRuleViolation("BR-25", "결재자가 올바르지 않습니다.")
    with transaction.atomic():
        clash = LeaveRequest.objects.filter(applicant=applicant, status__in=ACTIVE,
                                            start_date__lte=end, end_date__gte=start)  # fmt: skip
        if clash.exists():
            raise BusinessRuleViolation("BR-24", "기간이 겹치는 신청이 있습니다.")
        if days > selectors.balance(applicant, start.year).remaining:
            raise BusinessRuleViolation("BR-23", "남은 휴가 일수가 부족합니다.")
        return LeaveRequest.objects.create(applicant=applicant, approver=approver,
                                           start_date=start, end_date=end, days=days,
                                           reason=reason)  # fmt: skip


def _change(leave: LeaveRequest, action: str, actor) -> str:
    owner = leave.approver_id if action in ("approve", "reject") else leave.applicant_id
    if owner != actor.pk:
        raise PermissionDenied
    status = domain.next_status(action, leave.status)
    if status is None:
        raise BusinessRuleViolation("BR-28", "할 수 없는 상태 변경입니다.")
    return status


def _add_used(leave: LeaveRequest, delta: int) -> None:
    row, _ = LeaveBalance.objects.get_or_create(user_id=leave.applicant_id,
                                                year=leave.start_date.year)  # fmt: skip
    LeaveBalance.objects.filter(pk=row.pk).update(used=F("used") + delta)


@transaction.atomic
def approve(leave: LeaveRequest, actor) -> LeaveRequest:
    leave.status = _change(leave, "approve", actor)
    leave.decided_at = timezone.now()
    _add_used(leave, leave.days)
    leave.save()
    return leave


@transaction.atomic
def reject(leave: LeaveRequest, actor, reason: str) -> LeaveRequest:
    status = _change(leave, "reject", actor)
    if not reason.strip():
        raise BusinessRuleViolation("BR-26", "반려 사유를 입력하세요.")
    leave.status, leave.reject_reason, leave.decided_at = status, reason, timezone.now()
    leave.save()
    return leave


@transaction.atomic
def cancel(leave: LeaveRequest, actor) -> LeaveRequest:
    status = _change(leave, "cancel", actor)
    if leave.status == LeaveRequest.Status.APPROVED:
        if leave.start_date <= timezone.localdate():
            raise BusinessRuleViolation("BR-27", "이미 시작한 휴가는 취소할 수 없습니다.")
        _add_used(leave, -leave.days)
    leave.status = status
    leave.save()
    return leave
