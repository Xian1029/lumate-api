"""Server-side Studio pairing configuration; never expose stored secrets."""
from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values, set_key
from fastapi import HTTPException

from config import settings
from libs.encryption import decrypt_value, encrypt_value

_FIELDS = {
    "studio_integration_enabled": "STUDIO_INTEGRATION_ENABLED",
    "studio_api_url": "STUDIO_API_URL",
    "studio_public_url": "STUDIO_PUBLIC_URL",
    "studio_client_id": "STUDIO_CLIENT_ID",
    "studio_origin": "STUDIO_ORIGIN",
    "studio_return_url": "STUDIO_RETURN_URL",
}
_SECRETS = {
    "studio_client_secret": "STUDIO_CLIENT_SECRET_ENCRYPTED",
    "studio_webhook_secret": "STUDIO_WEBHOOK_SECRET_ENCRYPTED",
}


def _path() -> Path | None:
    configured = os.environ.get("LOCAL_ENV_FILE")
    if not configured:
        return None
    return Path(configured).expanduser().resolve()


def validate_url(value: str, field: str) -> str:
    value = value.strip().rstrip("/")
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
        raise HTTPException(422, f"{field} 必须是有效的 HTTP(S) 地址，且不能包含账号或密码")
    return value


def reload_studio_config() -> None:
    """Refresh the current worker from the shared server-side volume."""
    path = _path()
    if path is None or not path.exists():
        return
    values = dotenv_values(path, interpolate=False)
    for field, key in _FIELDS.items():
        value = values.get(key)
        if value is not None:
            setattr(settings, field, value.lower() in {"1", "true", "yes", "on"} if field == "studio_integration_enabled" else value)
    for field, key in _SECRETS.items():
        value = values.get(key)
        if value:
            decrypted = decrypt_value(value)
            if decrypted.startswith("enc:"):
                raise HTTPException(503, "Studio 密钥无法解密，请检查 ENCRYPTION_KEY")
            setattr(settings, field, decrypted)


def public_status() -> dict:
    reload_studio_config()
    return {
        "enabled": settings.studio_integration_enabled,
        "api_url": settings.studio_api_url,
        "public_url": settings.studio_public_url,
        "client_id": settings.studio_client_id,
        "origin": settings.studio_origin,
        "return_url": settings.studio_return_url,
        "client_secret_configured": bool(settings.studio_client_secret),
        "webhook_secret_configured": bool(settings.studio_webhook_secret),
    }


def save_studio_config(values: dict) -> dict:
    if not settings.encryption_key:
        raise HTTPException(503, "请先配置 ENCRYPTION_KEY，才能保存 Studio 密钥")
    path = _path()
    if path is None:
        raise HTTPException(503, "服务器未配置持久化配置文件 LOCAL_ENV_FILE")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(mode=0o600, exist_ok=True)
    os.chmod(path, 0o600)
    for field, key in _FIELDS.items():
        if field in values:
            value = values[field]
            set_key(str(path), key, "true" if value is True else "false" if value is False else str(value), quote_mode="always")
    for field, key in _SECRETS.items():
        if values.get(field):
            encrypted = encrypt_value(values[field])
            if not encrypted.startswith("enc:"):
                raise HTTPException(503, "Studio 密钥加密失败，请检查 ENCRYPTION_KEY")
            set_key(str(path), key, encrypted, quote_mode="always")
    os.chmod(path, 0o600)
    return public_status()
