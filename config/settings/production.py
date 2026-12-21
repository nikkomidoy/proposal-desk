from django.core.exceptions import ImproperlyConfigured

from .base import *

if len(SECRET_KEY) < 50:
    raise ImproperlyConfigured("DJANGO_SECRET_KEY must be set to at least 50 random characters.")

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

# Caddy terminates TLS and is the only thing that can reach gunicorn.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = env.bool("DJANGO_SECURE_SSL_REDIRECT", default=True)
SECURE_REDIRECT_EXEMPT = [r"^healthz$", r"^readyz$"]
SECURE_HSTS_SECONDS = 31536000
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SILENCED_SYSTEM_CHECKS = ["security.W005", "security.W021"]  # HSTS subdomains/preload: opt-in

if DBBACKUP_BUCKET := env("DBBACKUP_BUCKET", default=""):
    INSTALLED_APPS += ["dbbackup"]
    STORAGES["dbbackup"] = {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            "bucket_name": DBBACKUP_BUCKET,
            "region_name": env("AWS_REGION", default="us-east-2"),
            "default_acl": None,
        },
    }
    DBBACKUP_CLEANUP_KEEP = 14
