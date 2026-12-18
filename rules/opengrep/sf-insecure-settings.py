from config.settings.base import DATA_DIR, secret_key

# ruleid: sf-insecure-settings
SECRET_KEY = "django-insecure-0123456789abcdef"
# ruleid: sf-insecure-settings
ALLOWED_HOSTS = ["127.0.0.1", "*"]
# ruleid: sf-insecure-settings
CORS_ALLOW_ALL_ORIGINS = True

# ok: sf-insecure-settings
SECRET_KEY = secret_key(DATA_DIR)
# ok: sf-insecure-settings
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
