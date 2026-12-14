import os
import sys
import asyncio
import dotenv
import pytest

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


def pytest_configure(config):
    """應用程式在 import 時就讀取設定，因此必須在收集測試前隔離。"""
    patch = pytest.MonkeyPatch()
    config.add_cleanup(patch.undo)
    patch.setattr(dotenv, "load_dotenv", lambda *args, **kwargs: False)
    for key in list(os.environ):
        if key.startswith(("UBI_", "DISCORD_", "BG_POLL", "SPOTCHECK_")) or key in {
            "ADMIN_SYNC_KEY", "TEST_REVIEW_KEY", "BOT_API_KEYS", "SESSION_SECRET",
            "OWNER_ALERT_WEBHOOK_URL", "CLOUD_SYNC_URL", "CACHE_DB_PATH",
            "MOCK_MODE", "DEPLOY_MODE", "WEIGHTS_CONFIG_PATH", "PUBLIC_BASE_URL",
            "BG_POLLER_ENABLED", "INTERNAL_ADMIN_TOKEN", "DELTA_WATCH_INTERVAL_HOURS",
            "APPEAL_COOLDOWN_DAYS",
        }:
            patch.delenv(key)
    patch.setenv("BG_POLLER_ENABLED", "false")


@pytest.fixture(autouse=True)
def isolate_runtime_files(monkeypatch, tmp_path):
    """將 SQLite、設定檔和登入狀態副本限制在各測試的暫存目錄。"""
    from src.core import browser_auth, ubi_client

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("BG_POLLER_ENABLED", "false")
    monkeypatch.setattr(ubi_client, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(ubi_client, "_global_client", None)

    async def _blocked_silent_fetch(self, username, platform=None, profile_id=None):
        raise RuntimeError(
            "Tests must explicitly mock fetch_player_stats_silent; real Ubisoft API calls are blocked in pytest."
        )

    monkeypatch.setattr(ubi_client.UbisoftClient, "fetch_player_stats_silent", _blocked_silent_fetch)
    manager = browser_auth.BrowserAuthManager
    monkeypatch.setattr(manager, "_resolve_env_file", staticmethod(lambda: tmp_path / ".env"))
    monkeypatch.setattr(manager, "try_sync_from_launcher", lambda self: False)
    monkeypatch.setattr(
        browser_auth, "_browser_auth_manager",
        manager(session_file=tmp_path / "session.json", profile_dir=tmp_path / "browser"),
    )

@pytest.fixture(scope="session")
def event_loop():
    if sys.platform == "win32":
        loop = asyncio.WindowsSelectorEventLoopPolicy().new_event_loop()
    else:
        loop = asyncio.new_event_loop()
    yield loop
    loop.close()
