"""시험용 업무 앱 설정 (T-17). 시작할 때 자기 엑셀 양식을 등록한다."""

from django.apps import AppConfig


class RecordsConfig(AppConfig):
    name = "apps.records"

    def ready(self) -> None:
        from apps.core.excel.registry import register
        from apps.records.excel.forms import RECORD_FORM

        register(RECORD_FORM)
