import base64
import hashlib
import json

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


def _fernet() -> Fernet:
    digest = hashlib.sha256(b"upwork-tokens:" + settings.TOKEN_ENCRYPTION_KEY.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt(value: dict) -> str:
    return _fernet().encrypt(json.dumps(value).encode()).decode()


def decrypt(value: str) -> dict:
    """An unreadable value (key was rotated) counts as "not connected"."""
    if not value:
        return {}
    try:
        return json.loads(_fernet().decrypt(value.encode()))
    except InvalidToken:
        return {}
