"""휴가 조회 — 참고 구현."""

from dataclasses import dataclass

from django.db.models import Q, QuerySet, Sum

from apps.leaves.models import LeaveBalance, LeaveRequest


@dataclass(frozen=True)
class Balance:
    year: int
    granted: int
    used: int
    pending: int

    @property
    def remaining(self) -> int:
        return self.granted - self.used - self.pending


def visible_requests(user) -> QuerySet[LeaveRequest]:
    return LeaveRequest.objects.filter(Q(applicant=user) | Q(approver=user)).order_by(
        "-created_at", "-pk"
    )


def balance(user, year: int) -> Balance:
    row = LeaveBalance.objects.filter(user=user, year=year).first()
    pending = LeaveRequest.objects.filter(
        applicant=user, status=LeaveRequest.Status.PENDING, start_date__year=year
    ).aggregate(total=Sum("days"))["total"]
    return Balance(year, row.granted if row else 0, row.used if row else 0, pending or 0)
