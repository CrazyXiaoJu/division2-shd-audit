"""離線回歸測試。只使用虛構資料、暫存資料庫與記憶體 HTTP 傳輸。"""

import logging
from pathlib import Path
import shutil
import subprocess

from dotenv import dotenv_values
import httpx
import pytest
import yaml

from src import config
from src.core import scoring
from src.core.alerts import OwnerAlertNotifier
from src.providers.mock_provider import MockProvider
from tests.test_community_reports import _setup_test_env
from web.app import app


ROOT = Path(__file__).resolve().parents[1]


def test_example_does_not_enable_keys():
    env = dotenv_values(ROOT / ".env.example")
    for name in ("ADMIN_SYNC_KEY", "SESSION_SECRET", "BOT_API_KEYS"):
        assert env[name] == ""


def test_prior_example_placeholders_are_ignored(monkeypatch):
    placeholder = "replace-with-test-value"
    monkeypatch.setenv("ADMIN_SYNC_KEY", placeholder)
    monkeypatch.setenv("SESSION_SECRET", placeholder)
    monkeypatch.setenv("BOT_API_KEYS", f"sample:{placeholder},actual:configured")
    assert not config.get_admin_sync_key()
    assert not config.get_session_secret()
    assert config.get_bot_api_keys() == {"actual": "configured"}


@pytest.mark.parametrize("status", [204, 400, None])
async def test_alert_logs_omit_url_body_and_error(monkeypatch, caplog, status):
    marker = "SYNTHETIC_PRIVATE_MARKER"
    url = f"https://alerts.invalid/test/{marker}"
    monkeypatch.setenv("OWNER_ALERT_WEBHOOK_URL", url)
    caplog.set_level(logging.INFO)

    def respond(request):
        if status is None:
            raise httpx.ConnectError(marker, request=request)
        return httpx.Response(status, text=marker if status == 400 else "")

    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client)
    assert await OwnerAlertNotifier()._post_embed({}) is (status == 204)
    assert marker not in caplog.text


async def test_public_reports_do_not_return_discord_id_but_preserve_raw_data(monkeypatch, tmp_path):
    _, db = _setup_test_env(monkeypatch, tmp_path)
    stats = MockProvider.MOCK_DATABASE["case_clean"].model_copy(deep=True)
    stats.raw_data = {"private": "SYNTHETIC_RAW_MARKER"}
    await db.set_cached_player(stats)
    await db.complete_claim_profile(
        ubi_profile_id=stats.profile_id, ubi_username=stats.username,
        platform=stats.platform.value, discord_user_id="SYNTHETIC_DISCORD_USER", guild_id="",
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        for path, payload in [
            ("/api/audit", {"username": stats.username}),
            ("/api/audit", {"username": stats.username}),
            ("/api/audit/batch", {"usernames": [stats.username]}),
        ]:
            response = await client.post(path, json={**payload, "platform": "uplay"})
            assert response.status_code == 200
            body = response.json()
            report = body["results"][0]["data"] if "results" in body else body
            assert report["claim_status"]["is_claimed"]
            assert report["claim_status"]["claimed_by_discord"] is None
            assert "SYNTHETIC_DISCORD_USER" not in response.text
            assert report["raw_api_data"] == {"private": "SYNTHETIC_RAW_MARKER"}


async def test_weights_reload_refreshes_score_and_population(monkeypatch, tmp_path):
    _, db = _setup_test_env(monkeypatch, tmp_path)
    stats = MockProvider.MOCK_DATABASE["case_borderline"].model_copy(deep=True)
    await db.set_cached_player(stats)
    path = tmp_path / "weights.yaml"
    shutil.copyfile(ROOT / "config" / "weights.yaml", path)
    monkeypatch.setattr(scoring, "_global_scorer", scoring.AuditScorer(str(path)))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        payload = {"username": stats.username, "platform": "uplay"}
        before = (await client.post("/api/audit", json=payload)).json()
        assert before["scoring"]["total_score"] == 10
        assert before["population_pr"]["sample_size"] == 1
        new = yaml.safe_load(path.read_text(encoding="utf-8"))
        new["tracks"]["track1_headshot_and_hits"]["headshots_per_hour"]["tier_600_score"] = 30
        updated = await client.post(
            "/api/weights", json={"yaml": yaml.safe_dump(new)},
            headers={"X-Admin-Key": config.get_admin_sync_key()},
        )
        assert updated.status_code == 200
        after = (await client.post("/api/audit", json=payload)).json()
        assert after["scoring"]["total_score"] == 30
        assert after["population_pr"]["sample_size"] == 0


@pytest.mark.skipif(shutil.which("bash") is None, reason="需要 Bash")
def test_example_compatible_with_backup_scripts():
    subprocess.run(["bash", "-n", str(ROOT / ".env.example")], check=True)


@pytest.mark.skipif(
    any(shutil.which(cmd) is None for cmd in ("bash", "openssl", "tar")),
    reason="還原腳本需要 Bash、OpenSSL 和 tar",
)
def test_restore_rejects_archive_without_database(tmp_path):
    import os
    import secrets
    import tarfile

    folder = tmp_path / "backup"
    folder.mkdir()
    env = dict(os.environ, APP_DIR=str(folder), ENV_FILE=str(folder / ".env"),
               R2_BACKUP_PASSPHRASE=secrets.token_urlsafe(32))
    archive = tmp_path / "empty.tar.gz"
    with tarfile.open(archive, "w:gz"):
        pass
    encrypted = tmp_path / "empty.enc"
    subprocess.run(
        ["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", "100000", "-salt",
         "-in", str(archive), "-out", str(encrypted), "-pass", "env:R2_BACKUP_PASSPHRASE"],
        env=env, check=True,
    )
    result = subprocess.run(
        ["bash", str(ROOT / "deploy/r2_restore.sh"), "--dry-run", "--local", str(encrypted)],
        env=env, capture_output=True, text=True,
    )
    assert result.returncode != 0
    assert "shd_cache.db" in result.stderr


@pytest.mark.parametrize("invalid_yaml", ["[]", "tracks: null"])
async def test_invalid_weight_sections_do_not_overwrite_file(monkeypatch, tmp_path, invalid_yaml):
    _setup_test_env(monkeypatch, tmp_path)
    path = tmp_path / "current.yaml"
    shutil.copyfile(ROOT / "config" / "weights.yaml", path)
    original = path.read_bytes()
    monkeypatch.setattr(scoring, "_global_scorer", scoring.AuditScorer(str(path)))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(
            "/api/weights", json={"yaml": invalid_yaml},
            headers={"X-Admin-Key": config.get_admin_sync_key()},
        )
    assert response.status_code == 400
    assert path.read_bytes() == original
