"""배포 설정 (T-16, 아키텍처 §6, BR-24). localhost만 받고 데이터는 사용자 데이터 폴더에 둔다."""

import os
import sys
from pathlib import Path

from .base import *  # noqa: F403
from .base import database, secret_key

# 윈도는 LOCALAPPDATA, macOS 는 Application Support (아키텍처 §4)
_HOME_DATA = ("Library", "Application Support") if sys.platform == "darwin" else (".local", "share")
_APP_DATA = Path(os.environ.get("LOCALAPPDATA") or Path.home().joinpath(*_HOME_DATA))
DATA_DIR = _APP_DATA / "{{project}}"

DEBUG = False
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]

DATABASES = database(DATA_DIR)
SECRET_KEY = secret_key(DATA_DIR)

# 500 의 원인을 데이터 폴더에만 남긴다. 외부로 보내지 않는다 (BR-24).
_LOG_DIR = DATA_DIR / "logs"
_LOG_DIR.mkdir(parents=True, exist_ok=True)
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"line": {"format": "{asctime} {levelname} {name} {message}", "style": "{"}},
    "handlers": {
        "file": {
            "class": "logging.handlers.RotatingFileHandler",
            "filename": _LOG_DIR / "app.log",
            "maxBytes": 1024 * 1024,
            "backupCount": 3,
            "encoding": "utf-8",
            "delay": True,
            "level": "ERROR",
            "formatter": "line",
        }
    },
    "root": {"handlers": ["file"], "level": "ERROR"},
}
