"""Administrator Studio pairing can be saved without returning secrets."""
from pathlib import Path
from cryptography.fernet import Fernet
from dotenv import dotenv_values
import pytest

from config import settings
from routers.studio_integration import StudioAdminConfig, put_studio_admin_config
import services.studio_config as studio_config
import libs.encryption as encryption


@pytest.mark.asyncio
async def test_admin_pairing_saves_encrypted_secrets_and_retains_them(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("LOCAL_ENV_FILE", str(tmp_path / "runtime.env"))
    monkeypatch.setattr(settings, "encryption_key", Fernet.generate_key().decode())
    monkeypatch.setattr(encryption, "_init_done", False)
    body = StudioAdminConfig(
        enabled=True, api_url="http://studio:4317", public_url="https://studio.example.com",
        client_id="school-platform", origin="https://lumate.example.com",
        return_url="https://lumate.example.com/studio-return",
        client_secret="client-secret-long-enough", webhook_secret="w" * 32,
    )
    status = await put_studio_admin_config(body, _=object())
    assert status["enabled"] is True
    assert status["client_id"] == "school-platform"
    assert status["client_secret_configured"] is True
    assert "client_secret" not in status and "webhook_secret" not in status
    text = (tmp_path / "runtime.env").read_text()
    assert "client-secret-long-enough" not in text
    assert dotenv_values(tmp_path / "runtime.env")["STUDIO_CLIENT_SECRET_ENCRYPTED"].startswith("enc:")
    assert (tmp_path / "runtime.env").stat().st_mode & 0o777 == 0o600
    monkeypatch.setattr(settings, "studio_client_secret", "")
    assert studio_config.public_status()["client_secret_configured"] is True
