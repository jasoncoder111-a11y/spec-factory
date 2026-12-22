"""시작할 때 한 번 하는 일 (G2-01, A06-04, API-C01, AC-17.4).

런처(마이그레이션 직후)와 개발 서버 진입점(config.dev_wsgi)이 부른다. 화면·API 의 GET 은
앱 정보를 읽기만 한다. GET 이 쓰면 쓰기 잠금 밖이라 되돌리기와 겹칠 수 있었다.
설정·시계를 여기서 모아 services 에 넘긴다(조립).
"""

from django.conf import settings
from django.utils import timezone

from apps.core.models import AppInfo
from apps.core.services import sync_app_info


def record_app_info() -> AppInfo:
    """앱 정보 행을 지금 실행하는 앱의 설정에 맞춘다 (G2-01, A06-04, API-C01)."""
    build: dict[str, str | int] = {
        "app_version": settings.APP_VERSION,
        "commit_sha": settings.COMMIT_SHA,
        "bundle_sha256": settings.BUNDLE_SHA256,
        "form_version": settings.FORM_VERSION,
    }
    return sync_app_info(build, timezone.now())
