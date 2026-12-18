from django.utils.html import format_html
from django.utils.safestring import SafeString, mark_safe


def bad(name: str) -> str:
    # ruleid: sf-mark-safe
    return mark_safe("<b>" + name + "</b>")


def bad2(name: str) -> str:
    # ruleid: sf-mark-safe
    return SafeString(name)


def good(name: str) -> str:
    # ok: sf-mark-safe
    return format_html("<b>{}</b>", name)
