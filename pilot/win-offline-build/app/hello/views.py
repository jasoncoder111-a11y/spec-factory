"""T-04 시험 화면: 서버·DB·마이그레이션이 동작하는지 한 화면에 보인다."""

from django.contrib.contenttypes.models import ContentType
from django.http import HttpRequest, HttpResponse


def index(request: HttpRequest) -> HttpResponse:
    count = ContentType.objects.count()
    body = (
        "<!doctype html><meta charset='utf-8'><title>T-04 시험</title>"
        "<h1>SpecFactory T-04 오프라인 빌드 시험: 동작함</h1>"
        f"<p>마이그레이션 적용 확인: content type {count}개</p>"
    )
    return HttpResponse(body)


def health(request: HttpRequest) -> HttpResponse:
    return HttpResponse(f"ok {ContentType.objects.count()}", content_type="text/plain")
