from .base import *

SECRET_KEY = "test-only"
TOKEN_ENCRYPTION_KEY = "test-only"
ALLOWED_HOSTS = ["*"]
ANTHROPIC_API_KEY = "test-key"
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
TASKS = {"default": {"BACKEND": "django.tasks.backends.immediate.ImmediateBackend"}}
AXES_ENABLED = False
