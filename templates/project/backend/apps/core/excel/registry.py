"""엑셀 양식 등록표 (T-17, F-16). 업무 앱이 AppConfig.ready() 에서 자기 양식을 더한다."""

from apps.core.domain import ExcelForm

_FORMS: dict[str, ExcelForm] = {}


def register(form: ExcelForm) -> None:
    """양식을 이름으로 등록한다 (T-17, F-16, 개방·폐쇄)."""
    _FORMS[form.name] = form


def get_form(name: str) -> ExcelForm:
    """이름으로 양식을 찾는다. 없으면 KeyError (T-17, API-C06)."""
    return _FORMS[name]
