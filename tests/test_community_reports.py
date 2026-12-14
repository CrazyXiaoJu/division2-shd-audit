"""
社群人工檢舉、審核建檔、已認證作弊者改名追蹤與權限保護整合測試
"""

from pathlib import Path
from fastapi.testclient import TestClient
import pytest

import src.core.browser_auth as browser_auth_mod
import src.core.ubi_client as ubi_client_mod
from src.models import Platform, PlayerStats
from src.providers.ubi_provider import PlayerNotFoundError
from src.storage.cache_db import CacheDB
from web.app import app
import web.routes as web_routes


def _setup_test_env(monkeypatch, tmp_path: Path, admin_key: str = "admin-test-secret-key"):
    tmp_path.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DEPLOY_MODE", "cloud")
    monkeypatch.setenv("ADMIN_SYNC_KEY", admin_key)
    monkeypatch.setenv("MOCK_MODE", "false")

    db_path = str(tmp_path / "community_test.db")
    cache_db = CacheDB(db_path=db_path)
    client = ubi_client_mod.UbisoftClient(
        cache_db=cache_db,
        token_cache_path=tmp_path / "token_cache.json",
        use_mock=False,
    )
    auth_mgr = browser_auth_mod.BrowserAuthManager(
        session_file=tmp_path / "local_session.json",
        profile_dir=tmp_path / "ubi_profile",
    )

    monkeypatch.setattr(ubi_client_mod, "_global_client", client)
    monkeypatch.setattr(browser_auth_mod, "_browser_auth_manager", auth_mgr)
    monkeypatch.setattr(web_routes, "get_ubi_client", lambda: client)
    monkeypatch.setattr(web_routes, "get_browser_auth_manager", lambda: auth_mgr)
    web_routes._ip_rate_limiter.reset()
    web_routes._login_brute_force_guard.reset()
    return client, cache_db


def test_guest_report_validation_and_rate_limit(monkeypatch, tmp_path):
    """驗證舉報頁面、無效網址拒絕、字數限制與單 IP 每小時 3 筆上限"""
    client, _ = _setup_test_env(monkeypatch, tmp_path)

    async def fake_lookup(username: str, platform: Platform = Platform.UPLAY):
        return (f"pid-{username.lower()}", username)

    monkeypatch.setattr(client._ubi_provider, "lookup_profile_by_username", fake_lookup)

    with TestClient(app) as tc:
        # 1. 檢舉頁面可正常訪問且含外部圖床引導與 Discord 連結警告
        r_page = tc.get("/report?u=suspect_01&p=uplay")
        assert r_page.status_code == 200
        assert "Imgur" in r_page.text
        assert "Discord" in r_page.text

        ip_hdr = {"X-Real-IP": "203.0.113.99"}

        # 2. 無效網址（javascript: / 非法格式）被拒絕 (400)
        bad_url = tc.post(
            "/api/reports",
            json={
                "target_username": "case_bad_url",
                "platform": "uplay",
                "category": "實戰外掛（自瞄／改射速／透視）",
                "evidence_urls": ["javascript:alert(1)"],
                "description": "測試非法網址",
            },
            headers=ip_hdr,
        )
        assert bad_url.status_code == 400

        # 3. 超過 500 字說明被拒絕 (400)
        too_long = tc.post(
            "/api/reports",
            json={
                "target_username": "case_long",
                "platform": "uplay",
                "category": "實戰外掛（自瞄／改射速／透視）",
                "evidence_urls": ["https://imgur.com/a/valid1"],
                "description": "A" * 501,
            },
            headers=ip_hdr,
        )
        assert too_long.status_code == 400

        # 4. 同一 IP 連送 3 筆皆成功，第 4 筆觸發每小時限流 429
        for i in range(3):
            ok = tc.post(
                "/api/reports",
                json={
                    "target_username": f"case_rep_{i}",
                    "platform": "uplay",
                    "category": "實戰外掛（自瞄／改射速／透視）",
                    "evidence_urls": [f"https://imgur.com/a/ev{i}", f"https://youtu.be/vid{i}"],
                    "description": f"實戰自瞄佐證 #{i}",
                    "reporter_note": "匿名特工",
                },
                headers=ip_hdr,
            )
            assert ok.status_code == 200
            assert "待審佇列" in ok.json()["message"]

        r4 = tc.post(
            "/api/reports",
            json={
                "target_username": "case_rep_4",
                "platform": "uplay",
                "category": "其他違規",
                "evidence_urls": ["https://imgur.com/a/ev4"],
                "description": "第四筆應被擋下",
            },
            headers=ip_hdr,
        )
        assert r4.status_code == 429


def test_admin_auth_approve_rename_tracking_and_revoke(monkeypatch, tmp_path):
    """驗證未授權拒絕、核准建檔、改名自動寫入 username_history、查新舊名皆命中與撤銷"""
    client, _ = _setup_test_env(monkeypatch, tmp_path, admin_key="super-admin-999")
    pid = "11111111-2222-3333-4444-555555555555"

    # 模擬玩家改名前後狀態
    state = {"current_name": "OldCheaterName"}

    async def fake_lookup(username: str, platform: Platform = Platform.UPLAY):
        if username.lower() == state["current_name"].lower():
            return (pid, state["current_name"])
        return None

    async def fake_get_stats(username: str, platform: Platform = Platform.UPLAY, debug_raw: bool = True, force_refresh: bool = False):
        if username.lower() != state["current_name"].lower():
            raise PlayerNotFoundError(f"查無特工 {username}")
        return PlayerStats(
            profile_id=pid,
            username=state["current_name"],
            platform=platform,
            total_playtime_hours=120.0,
            npc_kills=20000,
            weapon_hits=300000,
            headshot_hits=30000,
        )

    async def fake_batch_lookup(profile_ids, batch_size=20):
        return {pid: state["current_name"]}

    monkeypatch.setattr(client._ubi_provider, "lookup_profile_by_username", fake_lookup)
    monkeypatch.setattr(client._ubi_provider, "get_player_stats", fake_get_stats)
    monkeypatch.setattr(client._ubi_provider, "batch_lookup_profiles_by_ids", fake_batch_lookup)

    with TestClient(app) as tc:
        # 1. 未授權存取管理端點一律 403
        assert tc.get("/api/admin/reports").status_code == 403
        assert tc.post("/api/admin/reports/1/approve", json={"record_type": "confirmed_cheater"}).status_code == 403
        assert tc.post("/api/admin/verified", json={"username": "x", "record_type": "confirmed_cheater"}).status_code == 403
        assert tc.delete(f"/api/admin/verified/{pid}").status_code == 403
        assert tc.post("/api/admin/verified/refresh-names").status_code == 403

        # 2. 訪客提交舉報
        sub = tc.post(
            "/api/reports",
            json={
                "target_username": "OldCheaterName",
                "platform": "uplay",
                "category": "實戰外掛（自瞄／改射速／透視）",
                "evidence_urls": ["https://imgur.com/a/proof1"],
                "description": "暗區鎖頭實錄",
            },
            headers={"X-Real-IP": "198.51.100.10"},
        )
        assert sub.status_code == 200
        report_id = sub.json()["report_id"]

        # 3. 管理員登入（HttpOnly Cookie）並核准建檔
        bad_login = tc.post("/api/admin/login", json={"admin_key": "wrong"})
        assert bad_login.status_code == 403

        good_login = tc.post("/api/admin/login", json={"admin_key": "super-admin-999"})
        assert good_login.status_code == 200
        assert "shd_session" in tc.cookies

        ap = tc.post(
            f"/api/admin/reports/{report_id}/approve",
            json={
                "record_type": "confirmed_cheater",
                "summary": "2026/11 實戰影片核實自瞄",
            },
        )
        assert ap.status_code == 200
        assert ap.json()["verified_record"]["profile_id"] == pid

        # 4. 玩家改名為 NewCheaterAlias -> 管理員一鍵檢查改名狀態
        state["current_name"] = "NewCheaterAlias"
        ref = tc.post("/api/admin/verified/refresh-names")
        assert ref.status_code == 200
        assert ref.json()["renamed_count"] == 1

        # 5. 查詢「新名稱」命中同一筆認證紀錄且含完整歷史名稱
        q_new = tc.post(
            "/api/audit",
            json={"username": "NewCheaterAlias", "platform": "uplay"},
            headers={"X-Real-IP": "198.51.100.20"},
        )
        assert q_new.status_code == 200
        vr_new = q_new.json()["verified_record"]
        assert vr_new is not None
        assert vr_new["current_username"] == "NewCheaterAlias"
        hist_names = [h["username"] for h in vr_new["username_history"]]
        assert "OldCheaterName" in hist_names
        assert "NewCheaterAlias" in hist_names

        # 6. 查詢「舊名稱」也能反查 username_history 命中並自動回傳現用名稱與認證卡片
        q_old = tc.post(
            "/api/audit",
            json={"username": "OldCheaterName", "platform": "uplay"},
            headers={"X-Real-IP": "198.51.100.21"},
        )
        assert q_old.status_code == 200
        assert q_old.json()["verified_record"]["profile_id"] == pid
        assert q_old.json()["matched_via_old_name"] == "OldCheaterName"

        # 7. 撤銷認證紀錄後，再查即不再出現 verified_record
        del_resp = tc.delete(f"/api/admin/verified/{pid}")
        assert del_resp.status_code == 200

        q_after = tc.post(
            "/api/audit",
            json={"username": "NewCheaterAlias", "platform": "uplay"},
            headers={"X-Real-IP": "198.51.100.22"},
        )
        assert q_after.status_code == 200
        assert q_after.json()["verified_record"] is None


def test_review_key_only_allows_reports_not_weights_or_sync(monkeypatch, tmp_path):
    """驗證 TEST_REVIEW_KEY 僅可登入 /admin/reports 審核與建檔，嚴禁改權重或同步憑證"""
    _setup_test_env(monkeypatch, tmp_path, admin_key="main-admin-secret")
    monkeypatch.setenv("TEST_REVIEW_KEY", "reviewer-only-secret")

    with TestClient(app) as tc:
        # 1. 以 TEST_REVIEW_KEY 登入審核後台 -> 200 (預設對應 senior_admin)
        login = tc.post("/api/admin/login", json={"admin_key": "reviewer-only-secret"})
        assert login.status_code == 200
        assert login.json()["role"] == "senior_admin"

        # 2. 可正常讀取 /api/admin/reports 並手動建檔與撤銷
        assert tc.get("/api/admin/reports").status_code == 200
        up = tc.post(
            "/api/admin/verified",
            json={
                "username": "case_review_01",
                "platform": "uplay",
                "profile_id": "rev-pid-001",
                "record_type": "watchlist",
                "evidence_urls": ["https://imgur.com/a/rev1"],
                "summary": "審核員建檔測試",
            },
        )
        assert up.status_code == 200
        assert tc.delete("/api/admin/verified/rev-pid-001").status_code == 200

        # 3. 嚴禁使用 TEST_REVIEW_KEY 修改 /api/weights 或同步憑證 /api/admin/sync-session (一律 403)
        assert tc.post("/api/weights", json={"yaml": "tracks: {}"}).status_code == 403
        assert tc.post(
            "/api/weights",
            json={"yaml": "tracks: {}"},
            headers={"X-Admin-Key": "reviewer-only-secret"},
        ).status_code == 403
        assert tc.post(
            "/api/admin/sync-session",
            json={"ticket": "fake-ticket"},
            headers={"X-Admin-Key": "reviewer-only-secret"},
        ).status_code == 403


def test_owner_issue_revoke_dedicated_key_and_bruteforce_lockout(monkeypatch, tmp_path):
    """驗證 owner 發放／撤銷專屬金鑰、操作者紀錄、reviewer 越權攔截，以及連續失敗 5 次鎖定 15 分鐘"""
    _setup_test_env(monkeypatch, tmp_path, admin_key="owner-master-key")

    with TestClient(app) as tc_owner, TestClient(app) as tc_rev, TestClient(app) as tc_attacker:
        # 1. owner 登入並發放特定審核金鑰
        r_login = tc_owner.post("/api/admin/login", json={"admin_key": "owner-master-key"})
        assert r_login.status_code == 200
        assert r_login.json()["role"] == "owner"
        assert "shd_session" in tc_owner.cookies

        created = tc_owner.post("/api/admin/keys", json={"label": "TiM測試用"})
        assert created.status_code == 200
        raw_key = created.json()["raw_key"]
        key_id = created.json()["key"]["id"]
        assert raw_key.startswith("shd_rev_")
        assert created.json()["key"]["key_prefix"] == raw_key[:8]

        # 2. reviewer 以該專屬金鑰登入，可手動建檔並記錄 updated_by == "key:TiM測試用"
        rev_login = tc_rev.post("/api/admin/login", json={"admin_key": raw_key})
        assert rev_login.status_code == 200
        assert rev_login.json()["role"] == "reviewer"
        assert rev_login.json()["actor"] == "key:TiM測試用"

        up = tc_rev.post(
            "/api/admin/verified",
            json={
                "username": "case_tim_test",
                "platform": "uplay",
                "profile_id": "tim-pid-001",
                "record_type": "confirmed_cheater",
                "evidence_urls": ["https://imgur.com/a/tim1"],
                "summary": "測試建檔",
            },
        )
        assert up.status_code == 200
        assert up.json()["verified_record"]["updated_by"] == "key:TiM測試用"

        # 3. reviewer 嚴禁修改 /weights 或管理金鑰 (403)
        assert tc_rev.post("/api/weights", json={"yaml": "tracks: {}"}).status_code == 403
        assert tc_rev.get("/api/admin/keys").status_code == 403
        assert tc_rev.post("/api/admin/keys", json={"label": "unauthorized"}).status_code == 403

        # 4. owner 撤銷該金鑰後，reviewer 既有 Cookie 與重新登入皆立即失效 (403)
        revoke = tc_owner.post(f"/api/admin/keys/{key_id}/revoke")
        assert revoke.status_code == 200
        assert tc_rev.get("/api/admin/reports").status_code == 403
        assert tc_rev.post("/api/admin/login", json={"admin_key": raw_key}).status_code == 403

        # 5. 防暴力破解：同一 IP 連續輸錯 5 次 -> 第 5 次立即鎖定 15 分鐘 (429 + Retry-After)
        atk_hdr = {"X-Real-IP": "198.51.100.77"}
        for _ in range(4):
            bad = tc_attacker.post("/api/admin/login", json={"admin_key": "wrong-key"}, headers=atk_hdr)
            assert bad.status_code == 403

        r5 = tc_attacker.post("/api/admin/login", json={"admin_key": "wrong-key"}, headers=atk_hdr)
        assert r5.status_code == 429
        assert int(r5.headers["Retry-After"]) >= 890

        # 鎖定期間即使輸入正確金鑰亦維持 429
        r6 = tc_attacker.post("/api/admin/login", json={"admin_key": "owner-master-key"}, headers=atk_hdr)
        assert r6.status_code == 429


def test_verified_clean_whitelist_workflow(monkeypatch, tmp_path):
    """驗證人工複核白名單 (verified_clean) 簽名自動帶入、日期格式檢核、前台查詢回傳與撤銷流程"""
    client, _ = _setup_test_env(monkeypatch, tmp_path, admin_key="wl-admin-key")
    monkeypatch.setenv("OWNER_DISPLAY_NAME", "站長阿橘")
    pid = "whitelist-uuid-7777"

    async def fake_get_stats(username, platform=Platform.UPLAY, mode="live", force_refresh=False):
        return PlayerStats(
            username="CleanProAgent",
            profile_id=pid,
            platform=platform,
            total_playtime_hours=100.0,
            headshot_hits=80000,   # 800/hr 觀察區，確保不竄改原始客觀分數
            weapon_hits=500000,
            npc_kills=20000,
        )

    monkeypatch.setattr(client, "get_player_stats", fake_get_stats)

    with TestClient(app) as tc:
        login_res = tc.post("/api/admin/login", json={"admin_key": "wl-admin-key"})
        assert login_res.status_code == 200
        assert login_res.json()["signature_name"] == "站長阿橘"

        # 1. 驗證日期格式錯誤 -> 400
        bad_date = tc.post(
            "/api/admin/verified",
            json={
                "username": "CleanProAgent",
                "platform": "uplay",
                "profile_id": pid,
                "record_type": "verified_clean",
                "evidence_urls": [],
                "verifier_name": "",
                "verified_date": "2026/11/30",
            },
        )
        assert bad_date.status_code == 400

        # 2. 正確建檔（佐證連結選填可留空；留白 verifier_name 自動帶入站長簽名，留白日期自動帶入今日）
        ok = tc.post(
            "/api/admin/verified",
            json={
                "username": "CleanProAgent",
                "platform": "uplay",
                "profile_id": pid,
                "record_type": "verified_clean",
                "evidence_urls": [],
                "summary": "已透過實戰畫面與手部錄影確認為正常高玩",
                "verifier_name": "",
                "verified_date": "2026-11-30",
            },
        )
        assert ok.status_code == 200
        vr = ok.json()["verified_record"]
        assert vr["record_type"] == "verified_clean"
        assert vr["verifier_name"] == "站長阿橘"
        assert vr["verified_date"] == "2026-11-30"
        assert vr["evidence_urls"] == []

        # 3. 前台查詢命中白名單，且客觀原始數據與風險分數不被竄改
        q = tc.post(
            "/api/audit",
            json={"username": "CleanProAgent", "platform": "uplay"},
            headers={"X-Real-IP": "198.51.100.88"},
        )
        assert q.status_code == 200
        q_data = q.json()
        assert q_data["verified_record"]["record_type"] == "verified_clean"
        assert q_data["verified_record"]["verifier_name"] == "站長阿橘"
        assert q_data["verified_record"]["verified_date"] == "2026-11-30"
        assert q_data["scoring"]["total_score"] == 0.0  # WHITELIST_OVERRIDE 覆寫為 0.0
        assert q_data["scoring"]["raw_score"] == 20.0   # 保留完整計算出的 raw_score
        assert q_data["scoring"]["is_whitelisted"] is True

        # 4. 撤銷白名單後即不再顯示
        assert tc.delete(f"/api/admin/verified/{pid}").status_code == 200
        q2 = tc.post(
            "/api/audit",
            json={"username": "CleanProAgent", "platform": "uplay"},
            headers={"X-Real-IP": "198.51.100.89"},
        )
        assert q2.status_code == 200
        assert q2.json()["verified_record"] is None


def test_reviewer_bound_signature_cannot_be_spoofed(monkeypatch, tmp_path):
    """驗證專屬審核金鑰綁定 signature_name：無論手動建檔或核准舉報皆強制寫入綁定簽名，忽略前端偽造"""
    _setup_test_env(monkeypatch, tmp_path, admin_key="sig-owner-key")

    with TestClient(app) as tc_owner, TestClient(app) as tc_rev:
        assert tc_owner.post("/api/admin/login", json={"admin_key": "sig-owner-key"}).status_code == 200

        # 1. 站長發放金鑰：內部備註與專屬簽名不同；另發一組留白簽名驗證自動沿用內部備註
        k1 = tc_owner.post(
            "/api/admin/keys",
            json={"label": "TiM 試用金鑰", "signature_name": "TiM", "role": "senior_admin"},
        )
        assert k1.status_code == 200
        assert k1.json()["key"]["label"] == "TiM 試用金鑰"
        assert k1.json()["key"]["signature_name"] == "TiM"
        tim_raw_key = k1.json()["raw_key"]

        k2 = tc_owner.post("/api/admin/keys", json={"label": "管理員 Jerry", "signature_name": ""})
        assert k2.status_code == 200
        assert k2.json()["key"]["signature_name"] == "管理員 Jerry"

        # 2. TiM 登入 -> Session 綁定 signature_name == "TiM"
        rev_login = tc_rev.post("/api/admin/login", json={"admin_key": tim_raw_key})
        assert rev_login.status_code == 200
        assert rev_login.json()["signature_name"] == "TiM"

        # 3. TiM 嘗試在手動建檔偽造 verifier_name="冒充站長" -> 後端強制覆寫為 "TiM" 且自動帶入今日日期
        spoof_wl = tc_rev.post(
            "/api/admin/verified",
            json={
                "username": "AgentSignedWL",
                "platform": "uplay",
                "profile_id": "sig-wl-001",
                "record_type": "verified_clean",
                "evidence_urls": [],
                "summary": "實戰確認正常",
                "verifier_name": "冒充站長",
                "verified_date": "",
            },
        )
        assert spoof_wl.status_code == 200
        vr_wl = spoof_wl.json()["verified_record"]
        assert vr_wl["verifier_name"] == "TiM"
        assert len(vr_wl["verified_date"]) == 10 and vr_wl["verified_date"].count("-") == 2

        spoof_cheat = tc_rev.post(
            "/api/admin/verified",
            json={
                "username": "AgentSignedCheat",
                "platform": "uplay",
                "profile_id": "sig-cheat-001",
                "record_type": "confirmed_cheater",
                "evidence_urls": ["https://imgur.com/a/sig1"],
                "summary": "確認鎖頭",
                "verifier_name": "冒充其他人",
                "verified_date": "2026-12-01",
            },
        )
        assert spoof_cheat.status_code == 200
        assert spoof_cheat.json()["verified_record"]["verifier_name"] == "TiM"
        assert spoof_cheat.json()["verified_record"]["verified_date"] == "2026-12-01"

        # 4. 訪客舉報經 TiM 核准 -> 自動帶入 verifier_name == "TiM" 與 verified_date
        sub = tc_owner.post(
            "/api/reports",
            json={
                "target_username": "ReportedTarget",
                "platform": "uplay",
                "category": "實戰外掛（自瞄／改射速／透視）",
                "evidence_urls": ["https://youtu.be/sigtest123"],
                "description": "暗區瞬殺測試",
            },
            headers={"X-Real-IP": "198.51.100.99"},
        )
        assert sub.status_code == 200
        rep_id = sub.json()["report_id"]

        app_res = tc_rev.post(
            f"/api/admin/reports/{rep_id}/approve",
            json={
                "record_type": "confirmed_cheater",
                "profile_id": "sig-rep-pid-001",
                "summary": "核實外掛",
            },
        )
        assert app_res.status_code == 200
        assert app_res.json()["verified_record"]["verifier_name"] == "TiM"
        assert len(app_res.json()["verified_record"]["verified_date"]) == 10


def test_three_tier_rbac_boundaries(monkeypatch, tmp_path):
    """完整驗證三級可指派權限組 (senior_admin / reviewer / triage_viewer) 之所有 API 權限邊界"""
    _setup_test_env(monkeypatch, tmp_path, admin_key="rbac-owner-key")

    with (
        TestClient(app) as tc_owner,
        TestClient(app) as tc_senior,
        TestClient(app) as tc_reviewer,
        TestClient(app) as tc_triage,
    ):
        assert tc_owner.post("/api/admin/login", json={"admin_key": "rbac-owner-key"}).status_code == 200

        # 發放三組不同權限的金鑰
        k_senior = tc_owner.post(
            "/api/admin/keys",
            json={"label": "高階TiM", "signature_name": "TiM", "role": "senior_admin"},
        )
        k_rev = tc_owner.post(
            "/api/admin/keys",
            json={"label": "協審心腹A", "signature_name": "心腹A", "role": "reviewer"},
        )
        k_tri = tc_owner.post(
            "/api/admin/keys",
            json={"label": "志工B", "signature_name": "志工B", "role": "triage_viewer"},
        )
        assert k_senior.status_code == 200 and k_senior.json()["key"]["role"] == "senior_admin"
        assert k_rev.status_code == 200 and k_rev.json()["key"]["role"] == "reviewer"
        assert k_tri.status_code == 200 and k_tri.json()["key"]["role"] == "triage_viewer"

        assert tc_senior.post("/api/admin/login", json={"admin_key": k_senior.json()["raw_key"]}).status_code == 200
        assert tc_reviewer.post("/api/admin/login", json={"admin_key": k_rev.json()["raw_key"]}).status_code == 200
        assert tc_triage.post("/api/admin/login", json={"admin_key": k_tri.json()["raw_key"]}).status_code == 200

        # 建立一筆訪客待審舉報供測試
        sub = tc_owner.post(
            "/api/reports",
            json={
                "target_username": "RbacTarget01",
                "platform": "uplay",
                "category": "實戰外掛（自瞄／改射速／透視）",
                "evidence_urls": ["https://youtu.be/rbactest01"],
                "description": "權限測試舉報",
            },
            headers={"X-Real-IP": "198.51.100.120"},
        )
        assert sub.status_code == 200
        rep_id = sub.json()["report_id"]

        # === 1. triage_viewer（初審觀察員）===
        assert tc_triage.get("/api/admin/reports").status_code == 200
        tri_ok = tc_triage.post(
            f"/api/admin/reports/{rep_id}/triage",
            json={"triage_note": "影片 0:20 疑似透視，建議高階複核"},
        )
        assert tri_ok.status_code == 200
        assert tri_ok.json()["report"]["triage_by"] == "志工B"
        assert "疑似透視" in tri_ok.json()["report"]["triage_note"]

        # triage_viewer 禁止核准、駁回、建檔、刪除、改名更新
        assert tc_triage.post(
            f"/api/admin/reports/{rep_id}/approve",
            json={"record_type": "confirmed_cheater", "profile_id": "t-pid-1"},
        ).status_code == 403
        assert tc_triage.post(f"/api/admin/reports/{rep_id}/reject", json={"admin_note": "no"}).status_code == 403
        assert tc_triage.post(
            "/api/admin/verified",
            json={
                "username": "NoPermAgent",
                "platform": "uplay",
                "profile_id": "t-pid-2",
                "record_type": "confirmed_cheater",
                "evidence_urls": ["https://imgur.com/a/x"],
            },
        ).status_code == 403
        assert tc_triage.delete("/api/admin/verified/any-pid").status_code == 403
        assert tc_triage.post("/api/admin/verified/refresh-names").status_code == 403

        # === 2. senior_admin（高階管理員）===
        # 可建立與編輯白名單，但禁止改權重、管理金鑰、測試告警
        wl_ok = tc_senior.post(
            "/api/admin/verified",
            json={
                "username": "SeniorWLAgent",
                "platform": "uplay",
                "profile_id": "wl-senior-01",
                "record_type": "verified_clean",
                "evidence_urls": [],
                "summary": "高階確認清白",
            },
        )
        assert wl_ok.status_code == 200
        assert wl_ok.json()["verified_record"]["verifier_name"] == "TiM"
        assert tc_senior.post("/api/weights", json={"yaml": "tracks: {}"}).status_code == 403
        assert tc_senior.get("/api/admin/keys").status_code == 403
        assert tc_senior.post("/api/admin/alerts/test", json={"kind": "both"}).status_code == 403

        # === 3. reviewer（一般審核員）===
        # 可建檔 confirmed_cheater
        rev_cheat = tc_reviewer.post(
            "/api/admin/verified",
            json={
                "username": "RevCheatAgent",
                "platform": "uplay",
                "profile_id": "rev-cheat-01",
                "record_type": "confirmed_cheater",
                "evidence_urls": ["https://imgur.com/a/rc1"],
                "summary": "心腹建檔",
            },
        )
        assert rev_cheat.status_code == 200
        assert rev_cheat.json()["verified_record"]["verifier_name"] == "心腹A"

        # 嚴禁建立 verified_clean 白名單 -> 403
        assert tc_reviewer.post(
            "/api/admin/verified",
            json={
                "username": "IllegalWL",
                "platform": "uplay",
                "profile_id": "rev-wl-forbidden",
                "record_type": "verified_clean",
                "evidence_urls": [],
            },
        ).status_code == 403

        # 嚴禁覆寫既有的 verified_clean 白名單 -> 403
        assert tc_reviewer.post(
            "/api/admin/verified",
            json={
                "username": "SeniorWLAgent",
                "platform": "uplay",
                "profile_id": "wl-senior-01",
                "record_type": "watchlist",
                "evidence_urls": [],
            },
        ).status_code == 403

        # 嚴禁核准舉報為 verified_clean -> 403
        assert tc_reviewer.post(
            f"/api/admin/reports/{rep_id}/approve",
            json={"record_type": "verified_clean", "profile_id": "rep-wl-forbidden"},
        ).status_code == 403

        # 嚴禁刪除／撤銷任何已認證紀錄 -> 403
        assert tc_reviewer.delete("/api/admin/verified/rev-cheat-01").status_code == 403
        assert tc_reviewer.delete("/api/admin/verified/wl-senior-01").status_code == 403

        # senior_admin 可正常撤銷已認證紀錄 -> 200
        assert tc_senior.delete("/api/admin/verified/rev-cheat-01").status_code == 200
        assert tc_senior.delete("/api/admin/verified/wl-senior-01").status_code == 200


def test_whitelist_appeal_workflow_and_isolation(monkeypatch, tmp_path):
    """驗證白名單申覆全流程：?type=whitelist_appeal 預選、400 防呆、403 reviewer 限制、同目標舉報隔離與前後端一致化"""
    client, _ = _setup_test_env(monkeypatch, tmp_path, admin_key="appeal-owner-key")
    monkeypatch.setenv("BOT_API_KEYS", "testbot:appeal-bot-key")
    pid = "appeal-uuid-9999"

    async def fake_get_stats(username, platform=Platform.UPLAY, mode="live", force_refresh=False):
        return PlayerStats(
            username="AppealVeteran",
            profile_id=pid,
            platform=platform,
            total_playtime_hours=500.0,
            headshot_hits=850000,  # 1700/h -> 原本 Rule 1 HIGH_RISK (85.0)
            weapon_hits=4000000,
            npc_kills=100000,
        )

    monkeypatch.setattr(client, "get_player_stats", fake_get_stats)
    monkeypatch.setenv("SESSION_SECRET", "appeal-workflow-session-secret")

    import asyncio
    from src.core.discord_auth import DISCORD_SESSION_COOKIE_NAME, sign_payload

    async def _seed_appeal_binding():
        await client.cache_db.init_db()
        await client.cache_db.upsert_discord_user(
            discord_user_id="dc-appeal-vet",
            username="AppealVeteranDC",
            global_name="AppealVeteran",
            avatar="",
            guild_id="g1",
            guild_nickname="",
        )
        await client.cache_db.complete_claim_profile(
            ubi_profile_id=pid,
            ubi_username="AppealVeteran",
            platform="uplay",
            discord_user_id="dc-appeal-vet",
            guild_id="g1",
        )

    asyncio.run(_seed_appeal_binding())

    async def fake_silent_stats(username, platform=Platform.UPLAY, profile_id=None):
        return await fake_get_stats(username, platform=platform)

    monkeypatch.setattr(client, "fetch_player_stats_silent", fake_silent_stats)
    dc_cookie = sign_payload({"uid": "dc-appeal-vet", "gid": "g1"}, ttl_seconds=3600)

    with TestClient(app) as tc:
        # 1. /report?type=whitelist_appeal 預選申覆分類
        r_page = tc.get("/report?type=whitelist_appeal")
        assert r_page.status_code == 200
        assert 'value="核查結果申覆／白名單申請" data-i18n="report.cat_whitelist_appeal" selected' in r_page.text

        # 2. 送出白名單申覆（具備 Discord 登入＋本人 Ubisoft 綁定）
        tc.cookies.set(DISCORD_SESSION_COOKIE_NAME, dc_cookie)
        r_sub = tc.post(
            "/api/reports",
            json={
                "target_username": "AppealVeteran",
                "platform": "uplay",
                "category": "核查結果申覆／白名單申請",
                "evidence_urls": ["https://youtu.be/appeal_demo_01"],
                "description": "主玩突擊步槍配重火力速刷傳奇副本，附上實戰手部錄影。",
                "reporter_note": "AppealVeteran#1234",
            },
            headers={"X-Real-IP": "198.51.100.201"},
        )
        assert r_sub.status_code == 200
        sub_data = r_sub.json()
        assert sub_data["is_appeal"] is True
        appeal_id = sub_data["report_id"]

        # 3. 同目標透過 /api/bot/reports 提交作弊舉報 -> 必須與申覆嚴格隔離（不計入同組）
        r_bot_rep = tc.post(
            "/api/bot/reports",
            json={
                "target_player": "AppealVeteran",
                "platform": "uplay",
                "category": "實戰外掛（自瞄／改射速／透視）",
                "evidence_url": "https://youtu.be/cheater_report_01",
                "reason": "Bot 舉報測試",
                "reporter_name": "ReporterA",
            },
            headers={"X-Bot-Api-Key": "appeal-bot-key"},
        )
        assert r_bot_rep.status_code == 200
        assert r_bot_rep.json()["status"] == "created"
        bot_rep_id = r_bot_rep.json()["report_id"]

        # 4. owner 核發 reviewer 金鑰，驗證 reviewer 嘗試核准申覆為 verified_clean -> 403
        assert tc.post("/api/admin/login", json={"admin_key": "appeal-owner-key"}).status_code == 200
        rev_key_resp = tc.post(
            "/api/admin/keys",
            json={"label": "協審測試", "signature_name": "申覆測試員", "role": "reviewer"},
        )
        assert rev_key_resp.status_code == 200
        rev_key = rev_key_resp.json()["raw_key"]

        tc_rev = TestClient(app)
        assert tc_rev.post("/api/admin/login", json={"admin_key": rev_key}).status_code == 200
        assert tc_rev.post(
            f"/api/admin/reports/{appeal_id}/approve",
            json={"record_type": "verified_clean", "profile_id": pid},
        ).status_code == 403

        # 5. owner 嘗試將申覆單核准為 confirmed_cheater -> 400 防呆阻擋
        bad_approve = tc.post(
            f"/api/admin/reports/{appeal_id}/approve",
            json={"record_type": "confirmed_cheater", "profile_id": pid},
        )
        assert bad_approve.status_code == 400

        # 6. owner 核准申覆為 verified_clean -> 200，且不應誤合併同目標之作弊舉報單
        ok_approve = tc.post(
            f"/api/admin/reports/{appeal_id}/approve",
            json={"record_type": "verified_clean", "profile_id": pid},
        )
        assert ok_approve.status_code == 200
        app_data = ok_approve.json()
        assert app_data["verified_record"]["record_type"] == "verified_clean"
        assert app_data["merged_report_ids"] == [appeal_id]
        assert bot_rep_id not in app_data["merged_report_ids"]

        # 7. 驗證 /api/audit 與 /api/bot/player/ 皆回傳 is_whitelisted: True、CLEAN (0.0)
        r_audit = tc.post("/api/audit", json={"username": "AppealVeteran", "platform": "uplay"})
        assert r_audit.status_code == 200
        assert r_audit.json()["scoring"]["is_whitelisted"] is True
        assert r_audit.json()["scoring"]["risk_level"] == "CLEAN"
        assert r_audit.json()["scoring"]["total_score"] == 0.0
        assert r_audit.json()["scoring"]["raw_score"] == 85.0

        r_bot = tc.get(
            "/api/bot/player/AppealVeteran?platform=uplay",
            headers={"X-Bot-Api-Key": "appeal-bot-key"},
        )
        assert r_bot.status_code == 200
        assert r_bot.json()["risk"]["is_whitelisted"] is True
        assert r_bot.json()["risk"]["risk_level"] == "CLEAN"
        assert r_bot.json()["risk"]["total_score"] == 0.0
        assert r_bot.json()["risk"]["raw_score"] == 85.0
