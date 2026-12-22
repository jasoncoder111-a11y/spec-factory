"""개발 서버(runserver) WSGI 진입점 (G2-01, A06-04, API-C01).

서버 프로세스가 이 모듈을 불러올 때 앱 정보를 한 번 기록한다. 화면·API 의 GET 은 읽기만 한다.
배포 앱은 런처가 마이그레이션 직후에 같은 함수를 부른다(packaging/launcher.py, T-27).
아직 migrate 하지 않은 DB 면 기록을 건너뛰고 서버는 뜬다(runserver 가 마이그레이션 안내를
따로 보인다).
"""

import contextlib

from django.db import DatabaseError

from apps.core import startup
from config.wsgi import application

with contextlib.suppress(DatabaseError):
    startup.record_app_info()

__all__ = ["application"]
