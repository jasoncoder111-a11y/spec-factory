"""개발 설정 (T-16). 데이터는 backend/.data/ 에 둔다."""

from .base import *  # noqa: F403
from .base import BASE_DIR, database, secret_key

DATA_DIR = BASE_DIR / ".data"

DEBUG = True
# 개발 서버(runserver)는 시작할 때 앱 정보를 한 번 기록하는 진입점을 쓴다 (G2-01 A06-04).
WSGI_APPLICATION = "config.dev_wsgi.application"
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]

DATABASES = database(DATA_DIR)
SECRET_KEY = secret_key(DATA_DIR)
