"""배포 설정 (T-16, 아키텍처 §6, BR-24). localhost만 받고 데이터는 사용자 데이터 폴더에 둔다."""

import os
from pathlib import Path

from .base import *  # noqa: F403
from .base import database, secret_key

_APP_DATA = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share")
DATA_DIR = _APP_DATA / "{{project}}"

DEBUG = False
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]

DATABASES = database(DATA_DIR)
SECRET_KEY = secret_key(DATA_DIR)
