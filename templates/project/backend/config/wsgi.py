"""WSGI 진입점 (T-16). 배포 패키지의 launcher가 127.0.0.1에만 연다 (BR-24)."""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.packaged")

application = get_wsgi_application()
