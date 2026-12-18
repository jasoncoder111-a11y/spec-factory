"""개발 설정 (T-16). 데이터는 backend/.data/ 에 둔다."""

from .base import *  # noqa: F403
from .base import BASE_DIR, database, secret_key

DATA_DIR = BASE_DIR / ".data"

DEBUG = True
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]

DATABASES = database(DATA_DIR)
SECRET_KEY = secret_key(DATA_DIR)
