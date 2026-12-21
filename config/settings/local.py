from .base import *

DEBUG = True
SECRET_KEY = SECRET_KEY or "django-insecure-local-only"
TOKEN_ENCRYPTION_KEY = TOKEN_ENCRYPTION_KEY or SECRET_KEY
ALLOWED_HOSTS = ["localhost", "127.0.0.1"]
CSRF_TRUSTED_ORIGINS = ["http://localhost:5173"]
