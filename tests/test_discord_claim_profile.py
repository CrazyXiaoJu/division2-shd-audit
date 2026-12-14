"""
單元測試：Discord OAuth2 單群驗證登入 + Claim Profile 空頭帳號好友驗證 + 名稱／稱號特效整合
"""

from urllib.parse import parse_qs, urlparse

import pytest
from starlette.testclient import TestClient

from src.core.discord_auth import DISCORD_SESSION_COOKIE_NAME as SESSION_COOKIE_NAME
from src.core.ubi_verify import UbiVerifyClient
from src.models import Platform, PlayerStats
from tests.test_community_reports import _setup_test_env
from web.app import app
import web.routes as web_routes


@pytest.mark.asyncio
async def test_discord_oauth_single_guild_gate_and_logout(monkeypatch, tmp_path):
    """驗證 Discord OAuth2 僅允許指定群組成員登入，非成員導回提示且不發放 Session"""
    _setup_test_env(monkeypatch, tmp_path, admin_key="owner-oauth-secret")
    monkeypatch.setenv("DISCORD_CLIENT_ID", "test-client-id")
    monkeypatch.setenv("DISCORD_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setenv("DISCORD_REDIRECT_URI", "http://localhost:8000/auth/discord/callback")
    monkeypatch.setenv("DISCORD_ALLOWED_GUILD_IDS", "999888777")
    monkeypatch.setenv("SESSION_SECRET", "unit-test-session-secret-123456")

    async def fake_exchange(code: str):
        return {"access_token": f"tok-{code}"}

    async def fake_fetch_user(access_token: str):
        return {"id": "1234567890", "username": "agent_dc", "global_name": "Agent DC", "avatar": "av1"}

    monkeypatch.setattr(web_routes, "exchange_code_for_token", fake_exchange)
    monkeypatch.setattr(web_routes, "fetch_discord_user", fake_fetch_user)

    with TestClient(app) as tc:
        # 1. /auth/discord/login 應設定 state cookie 並導向 Discord OAuth2 (僅 identify guilds.members.read)
        r_login = tc.get("/auth/discord/login", follow_redirects=False)
        assert r_login.status_code == 302
        loc = r_login.headers["location"]
        parsed = urlparse(loc)
        qs = parse_qs(parsed.query)
        assert qs["scope"] == ["identify guilds.members.read"]
        state = qs["state"][0]

        # 2. 非指定群組成員 -> 拒絕發放認領權限，導回前端並帶 not_guild_member
        async def fake_not_member(token: str, guilds):
            return (False, "", None)

        monkeypatch.setattr(web_routes, "check_allowed_guild_membership", fake_not_member)
        r_cb_fail = tc.get(f"/auth/discord/callback?code=c1&state={state}", follow_redirects=False)
        assert r_cb_fail.status_code == 302
        assert "discord_auth_error=not_guild_member" in r_cb_fail.headers["location"]
        assert tc.get("/api/auth/me").json()["authenticated"] is False

        # 3. 群組成員 -> 寫入 users 表並核發 HttpOnly Session Cookie
        r_login2 = tc.get("/auth/discord/login", follow_redirects=False)
        state2 = parse_qs(urlparse(r_login2.headers["location"]).query)["state"][0]

        async def fake_is_member(token: str, guilds):
            return (True, "999888777", {"nick": "社群特工"})

        monkeypatch.setattr(web_routes, "check_allowed_guild_membership", fake_is_member)
        r_cb_ok = tc.get(f"/auth/discord/callback?code=c2&state={state2}", follow_redirects=False)
        assert r_cb_ok.status_code == 302
        assert "discord_auth=ok" in r_cb_ok.headers["location"]
        assert SESSION_COOKIE_NAME in tc.cookies

        me = tc.get("/api/auth/me").json()
        assert me["authenticated"] is True
        assert me["user"]["discord_user_id"] == "1234567890"
        assert me["user"]["guild_id"] == "999888777"

        # 4. 登出後應清除 Session
        r_out = tc.post("/auth/logout")
        assert r_out.status_code == 200
        assert tc.get("/api/auth/me").json()["authenticated"] is False


@pytest.mark.asyncio
async def test_discord_oauth_open_login_when_guild_ids_empty(monkeypatch, tmp_path):
    """驗證 DISCORD_ALLOWED_GUILD_IDS 為空或未設定時，僅請求 identify scope 且跳過群組成員檢查"""
    _setup_test_env(monkeypatch, tmp_path, admin_key="owner-oauth-open-secret")
    monkeypatch.setenv("DISCORD_CLIENT_ID", "test-client-id")
    monkeypatch.setenv("DISCORD_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setenv("DISCORD_REDIRECT_URI", "http://localhost:8000/auth/discord/callback")
    monkeypatch.setenv("DISCORD_ALLOWED_GUILD_IDS", "")
    monkeypatch.setenv("SESSION_SECRET", "unit-test-session-open-123456")

    async def fake_exchange(code: str):
        return {"access_token": f"tok-{code}"}

    async def fake_fetch_user(access_token: str):
        return {"id": "9988776655", "username": "open_agent", "global_name": "Open Agent", "avatar": "av2"}

    monkeypatch.setattr(web_routes, "exchange_code_for_token", fake_exchange)
    monkeypatch.setattr(web_routes, "fetch_discord_user", fake_fetch_user)

    with TestClient(app) as tc:
        r_login = tc.get("/auth/discord/login", follow_redirects=False)
        assert r_login.status_code == 302
        qs = parse_qs(urlparse(r_login.headers["location"]).query)
        assert qs["scope"] == ["identify"]
        state = qs["state"][0]

        r_cb = tc.get(f"/auth/discord/callback?code=c_open&state={state}", follow_redirects=False)
        assert r_cb.status_code == 302
        assert "discord_auth=ok" in r_cb.headers["location"]
        assert SESSION_COOKIE_NAME in tc.cookies

        me = tc.get("/api/auth/me").json()
        assert me["authenticated"] is True
        assert me["user"]["discord_user_id"] == "9988776655"
        assert me["user"]["guild_id"] == ""


@pytest.mark.asyncio
async def test_claim_profile_verify_style_allowlist_xss_and_admin_priority(monkeypatch, tmp_path):
    """驗證 Claim Profile 好友驗證、8 秒快取、拒絕邀請、XSS 過濾、管理員特效白名單與優先權"""
    client, cache_db = _setup_test_env(monkeypatch, tmp_path, admin_key="owner-claim-secret")
    await cache_db.init_db()
    monkeypatch.setenv("BOT_API_KEYS", "testbot:bot-claim-key")
    monkeypatch.setenv("SESSION_SECRET", "unit-test-claim-secret-789")
    monkeypatch.setenv("DISCORD_ALLOWED_GUILD_IDS", "111222333")
    web_routes._bot_live_rate_limiter.reset()
    web_routes._bot_cache_rate_limiter.reset()

    pid = "aaaa1111-2222-3333-4444-555566667777"
    sample = PlayerStats(
        profile_id=pid,
        username="ClaimedAgent",
        platform=Platform.UPLAY,
        total_playtime_hours=350.0,
        npc_kills=25000,
    )
    await cache_db.set_cached_player(sample)

    async def fake_get_stats(username, platform=Platform.UPLAY, mode="live", force_refresh=False):
        return sample

    monkeypatch.setattr(client, "get_player_stats", fake_get_stats)

    # 模擬獨立驗證空頭帳號客戶端
    verify_client = UbiVerifyClient()
    declined_calls = []
    pending_pool = set()

    async def fake_select_channel(*, allow_dev_mock: bool = False):
        return ("acc_12_tw2", "AutoVerifyBot")

    async def fake_pending(requester_pid: str, *, channel_id: str, allow_dev_mock: bool = False):
        assert channel_id == "acc_12_tw2"
        return requester_pid.lower() in pending_pool

    async def fake_decline(target_pid: str, *, channel_id: str, allow_dev_mock: bool = False):
        assert channel_id == "acc_12_tw2"
        declined_calls.append((channel_id, target_pid))
        pending_pool.discard(target_pid.lower())
        return True

    monkeypatch.setattr(verify_client, "select_verify_channel", fake_select_channel)
    monkeypatch.setattr(verify_client, "is_friend_request_pending", fake_pending)
    monkeypatch.setattr(verify_client, "decline_friend_request", fake_decline)
    monkeypatch.setattr(web_routes, "get_ubi_verify_client", lambda: verify_client)

    # 準備兩位已通過群組驗證的 Discord 使用者
    await cache_db.upsert_discord_user("dc-owner-1", "OwnerUser", guild_id="111222333")
    await cache_db.upsert_discord_user("dc-other-2", "OtherUser", guild_id="111222333")

    from src.core.discord_auth import sign_payload

    cookie_owner = sign_payload({"uid": "dc-owner-1", "gid": "111222333"}, ttl_seconds=3600)
    cookie_other = sign_payload({"uid": "dc-other-2", "gid": "111222333"}, ttl_seconds=3600)

    with TestClient(app) as tc:
        # 未登入不可發起認領
        assert tc.post("/api/claim/start", json={"username": "ClaimedAgent"}).status_code == 401

        # 登入為 dc-owner-1 發起認領
        tc.cookies.set(SESSION_COOKIE_NAME, cookie_owner)
        r_start = tc.post("/api/claim/start", json={"username": "ClaimedAgent", "platform": "uplay"})
        assert r_start.status_code == 200
        assert r_start.json()["challenge"]["ubi_profile_id"] == pid
        assert r_start.json()["challenge"]["verify_channel_id"] == "acc_12_tw2"
        assert r_start.json()["verify_account_name"] == "AutoVerifyBot"

        # 尚未送出好友邀請 -> verified=False
        r_v1 = tc.post("/api/claim/verify", json={"ubi_profile_id": pid})
        assert r_v1.status_code == 200
        assert r_v1.json()["verified"] is False

        # 送出好友邀請後再次驗證 -> 成功認領並順手呼叫 Decline
        pending_pool.add(pid.lower())
        r_v2 = tc.post("/api/claim/verify", json={"ubi_profile_id": pid})
        assert r_v2.status_code == 200
        assert r_v2.json()["verified"] is True
        assert declined_calls == [("acc_12_tw2", pid)]

        # 其他人不可修改（403）且不可重複認領（409）
        tc.cookies.set(SESSION_COOKIE_NAME, cookie_other)
        assert tc.post("/api/claim/start", json={"username": "ClaimedAgent"}).status_code == 409
        assert tc.put(
            f"/api/claim/profile/{pid}/style",
            json={"custom_title": "盜用稱號", "name_style": "solid", "name_color_primary": "#FF6B00"},
        ).status_code == 403

        # 本人可自由套用所有完整特效（包含 holographic 與 crimson），且最多可設定 3 個自訂稱號
        tc.cookies.set(SESSION_COOKIE_NAME, cookie_owner)

        # 超過 3 個稱號 -> 400 拒絕並提示聯繫站長或管理員申請
        r_over3 = tc.put(
            f"/api/claim/profile/{pid}/style",
            json={
                "name_style": "holographic",
                "custom_titles": [
                    {"title_text": "稱號一", "badge_style": "gold"},
                    {"title_text": "稱號二", "badge_style": "cyan"},
                    {"title_text": "稱號三", "badge_style": "crimson"},
                    {"title_text": "稱號四", "badge_style": "purple"},
                ],
            },
        )
        assert r_over3.status_code == 400
        assert "每人最多可自行新增3個自訂稱號" in r_over3.json()["detail"]

        # 設定 3 個稱號 + 含 HTML 標籤 XSS 過濾 + 全面開放的 crimson / holographic 特效
        r_style = tc.put(
            f"/api/claim/profile/{pid}/style",
            json={
                "name_style": "holographic",
                "name_color_primary": "#7DD3FC",
                "name_color_secondary": "#C084FC",
                "name_color_tertiary": "#F472B6",
                "custom_titles": [
                    {"title_text": "  <b>暗區</b>獨行俠<script>alert(1)</script>  ", "badge_style": "cyan"},
                    {"title_text": "緋紅突擊手", "badge_style": "crimson"},
                    {"title_text": "全息特工", "badge_style": "holographic"},
                ],
            },
        )
        assert r_style.status_code == 200
        saved_cp = r_style.json()["claimed_profile"]
        assert "<" not in saved_cp["custom_title"]
        assert saved_cp["custom_title"] == "暗區獨行俠alert(1)"
        assert len(saved_cp["custom_titles"]) == 3

        # 查詢 /api/audit 與 /api/bot/player 應即時生效且保持向下相容
        r_audit = tc.post("/api/audit", json={"username": "ClaimedAgent", "platform": "uplay"})
        assert r_audit.status_code == 200
        audit_data = r_audit.json()
        assert audit_data["name_effect"]["style"] == "holographic"
        assert audit_data["playstyle_tags"][0]["label"] == "暗區獨行俠alert(1)"
        assert audit_data["playstyle_tags"][0]["color"] == "cyan"
        assert audit_data["playstyle_tags"][1]["label"] == "緋紅突擊手"
        assert audit_data["playstyle_tags"][1]["color"] == "crimson"
        assert audit_data["playstyle_tags"][2]["label"] == "全息特工"
        assert audit_data["playstyle_tags"][2]["color"] == "holographic"

        r_bot = tc.get("/api/bot/player/ClaimedAgent", headers={"X-Bot-Api-Key": "bot-claim-key"})
        assert r_bot.status_code == 200
        assert r_bot.json()["playstyle_tags"][0]["label"] == "暗區獨行俠alert(1)"

        # 若管理員另外頒發了專屬稱號，管理員專屬稱號仍安全共存且置頂
        r_admin = tc.post(
            "/api/admin/custom-titles",
            headers={"X-Admin-Key": "owner-claim-secret"},
            json={
                "target": "ClaimedAgent",
                "title_text": "站長親頒",
                "badge_style": "crimson",
                "name_style": "solid",
                "name_color_primary": "#FF0000",
            },
        )
        assert r_admin.status_code == 200

        r_audit2 = tc.post("/api/audit", json={"username": "ClaimedAgent", "platform": "uplay"})
        assert r_audit2.status_code == 200
        audit2 = r_audit2.json()
        assert audit2["name_effect"]["style"] == "solid"
        assert audit2["playstyle_tags"][0]["label"] == "站長親頒"
        assert audit2["playstyle_tags"][1]["label"] == "暗區獨行俠alert(1)"

        # 驗證 hide_system_tags 開關（正常可隱藏、異常強制揭露、管理員稱號永遠保留）
        # 1) 正常 CLEAN 玩家開啟 hide_system_tags=True -> 僅保留管理員稱號與玩家自訂稱號，隱藏系統流派稱號
        r_hide = tc.put(
            f"/api/claim/profile/{pid}/style",
            json={
                "name_style": "solid",
                "name_color_primary": "#FF6B00",
                "custom_titles": [{"title_text": "玩家自訂", "badge_style": "cyan"}],
                "hide_system_tags": True,
            },
        )
        assert r_hide.status_code == 200
        assert r_hide.json()["claimed_profile"]["hide_system_tags"] is True

        r_audit_clean = tc.post("/api/audit", json={"username": "ClaimedAgent", "platform": "uplay"})
        assert r_audit_clean.status_code == 200
        clean_tags = r_audit_clean.json()["playstyle_tags"]
        assert r_audit_clean.json()["claim_status"]["is_clean_no_anomaly"] is True
        assert [t["label"] for t in clean_tags] == ["站長親頒", "玩家自訂"]

        r_bot_clean = tc.get("/api/bot/player/ClaimedAgent", headers={"X-Bot-Api-Key": "bot-claim-key"})
        assert r_bot_clean.status_code == 200
        assert [t["label"] for t in r_bot_clean.json()["playstyle_tags"]] == ["站長親頒", "玩家自訂"]

        # 1b) 逐一隱藏特定系統流派稱號（例如只隱藏 SHD_VETERAN）-> 其餘系統稱號保留，且 system_playstyle_tags 完整回傳
        all_sys_codes = [t["code"] for t in r_audit_clean.json().get("system_playstyle_tags") or []]
        if all_sys_codes:
            target_hide = all_sys_codes[0]
            r_partial_hide = tc.put(
                f"/api/claim/profile/{pid}/style",
                json={
                    "name_style": "solid",
                    "name_color_primary": "#FF6B00",
                    "custom_titles": [{"title_text": "玩家自訂", "badge_style": "cyan"}],
                    "hide_system_tags": False,
                    "hidden_system_tags": [target_hide],
                },
            )
            assert r_partial_hide.status_code == 200
            assert r_partial_hide.json()["claimed_profile"]["hidden_system_tags"] == [target_hide]
            r_audit_partial = tc.post("/api/audit", json={"username": "ClaimedAgent", "platform": "uplay"})
            assert r_audit_partial.status_code == 200
            partial_codes = [t["code"] for t in r_audit_partial.json()["playstyle_tags"]]
            assert target_hide not in partial_codes
            for other_code in all_sys_codes[1:]:
                assert other_code in partial_codes

        # 1c) 驗證 card_renderer 在沒有自訂稱號時也能透過 fallback_name_effect 渲染 solid 名稱特效
        from src.core.card_renderer import _resolve_name_effect
        assert _resolve_name_effect([], fallback_name_effect={"style": "solid", "primary": "#FF6B00"}) == (
            "solid",
            "#FF6B00",
            "",
            "",
        )

        # 2) 同一玩家若數據異常（例如爆頭率與擊殺數異常觸發非 CLEAN）-> 強制忽略 hide_system_tags，公開所有系統標籤
        anom_sample = PlayerStats(
            profile_id=pid,
            username="ClaimedAgent",
            platform=Platform.UPLAY,
            total_playtime_hours=1600.0,
            npc_kills=800000,
            headshot_kills=750000,
            weapon_hits=1500000,
            headshot_hits=1200000,  # 750/h -> +20
            shd_level=80000,
            xp_ow=1800000000,       # 1.125M/h -> +8, 總分 28 (WATCHLIST)
        )

        async def fake_anom_stats(username, platform=Platform.UPLAY, mode="live", force_refresh=False):
            return anom_sample

        await cache_db.set_cached_player(anom_sample)
        monkeypatch.setattr(client, "get_player_stats", fake_anom_stats)
        r_audit_anom = tc.post("/api/audit", json={"username": "ClaimedAgent", "platform": "uplay"})
        assert r_audit_anom.status_code == 200
        anom_data = r_audit_anom.json()
        assert anom_data["claim_status"]["is_clean_no_anomaly"] is False
        assert any(not t.get("is_custom") for t in anom_data["playstyle_tags"])
        assert any(t["label"] == "站長親頒" for t in anom_data["playstyle_tags"])

        # 切回正常樣本供後續解綁測試
        await cache_db.set_cached_player(sample)
        monkeypatch.setattr(client, "get_player_stats", fake_get_stats)

        # 其他人不可解除綁定 (403)
        tc.cookies.set(SESSION_COOKIE_NAME, cookie_other)
        assert tc.delete(f"/api/claim/profile/{pid}").status_code == 403

        # 本人解除綁定 -> 清除自訂稱號與特效、釋放額度，且管理員後台稱號「站長親頒」完全不受影響
        tc.cookies.set(SESSION_COOKIE_NAME, cookie_owner)
        r_unbind = tc.delete(f"/api/claim/profile/{pid}")
        assert r_unbind.status_code == 200
        assert tc.get("/api/auth/me").json()["claimed_profiles"] == []

        r_audit3 = tc.post("/api/audit", json={"username": "ClaimedAgent", "platform": "uplay"})
        assert r_audit3.status_code == 200
        audit3 = r_audit3.json()
        assert audit3["claim_status"]["is_claimed"] is False
        assert audit3["playstyle_tags"][0]["label"] == "站長親頒"
        assert all(not t.get("is_claimed") for t in audit3["playstyle_tags"])

        # 解綁後 10 分鐘內不可連續反覆解綁 -> 重新綁定後第二次解綁應回傳 429
        r_re_start = tc.post("/api/claim/start", json={"username": "ClaimedAgent", "platform": "uplay"})
        assert r_re_start.status_code == 200
        pending_pool.add(pid.lower())
        r_re_verify = tc.post("/api/claim/verify", json={"ubi_profile_id": pid})
        assert r_re_verify.status_code == 200
        assert r_re_verify.json()["verified"] is True

        r_unbind_cd = tc.delete(f"/api/claim/profile/{pid}")
        assert r_unbind_cd.status_code == 429
        assert "分鐘後再試" in r_unbind_cd.json()["detail"]

        # 驗證零寬字元過濾與 PNG 分享卡渲染（管理員專屬稱號優先權）
        from src.storage.cache_db import sanitize_claimed_custom_title
        from src.core.card_renderer import _resolve_name_effect, render_share_card_png

        assert sanitize_claimed_custom_title("  \u200b\ufeff測試\u202e稱號  ") == "測試稱號"
        assert _resolve_name_effect(audit2["playstyle_tags"])[0] == "solid"
        png_bytes = render_share_card_png(
            username="ClaimedAgent",
            platform="uplay",
            total_score=15.0,
            risk_level="LOW",
            total_playtime_hours=350.0,
            real_hs_hit_rate=22.5,
            kills_per_hour=120.0,
            headshots_per_hour=30.0,
            commendation_score=1500,
            playstyle_tags=audit2["playstyle_tags"],
        )
        assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"


@pytest.mark.asyncio
async def test_verify_channel_reuse_dedicate_mock_and_sanitized_errors(monkeypatch, tmp_path):
    """驗證通道複用索引、專職排除 Round-Robin、Dev Mock 與錯誤訊息淨化"""
    from unittest.mock import AsyncMock, MagicMock

    client, cache_db = _setup_test_env(monkeypatch, tmp_path, admin_key="owner-vch-secret")
    await cache_db.init_db()
    monkeypatch.setenv("SESSION_SECRET", "unit-test-vch-secret-456")
    monkeypatch.setenv("DISCORD_ALLOWED_GUILD_IDS", "111222333")

    # 模擬 2 條通道
    p1 = MagicMock()
    p1.channel_name = "acc_1_jp"
    p1.close = AsyncMock()
    p1.get_valid_session = AsyncMock(return_value=("t1", "s1", "app1"))
    p1._get_auth_manager.return_value.get_session_data.return_value = {"profile_id": "verify-pid-1"}
    p1._throttle = AsyncMock()
    resp1 = MagicMock()
    resp1.status_code = 200
    resp1.json.return_value = {"profileId": "verify-pid-1", "nameOnPlatform": "ChannelOneVerifyID"}
    p1.client.get = AsyncMock(return_value=resp1)

    p2 = MagicMock()
    p2.channel_name = "acc_2_tw"
    p2.close = AsyncMock()
    p2.get_valid_session = AsyncMock(return_value=("t2", "s2", "app2"))
    p2._get_auth_manager.return_value.get_session_data.return_value = {"profile_id": "verify-pid-2"}
    p2._throttle = AsyncMock()
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"profileId": "verify-pid-2", "nameOnPlatform": "ChannelTwoVerifyID"}
    p2.client.get = AsyncMock(return_value=mock_resp)

    monkeypatch.setattr(client, "_providers", [p1, p2], raising=False)

    # 1. 未設定 UBI_VERIFY_CHANNEL_INDEX -> 自動從健康通道隨機派發且避開連續重複同一條
    monkeypatch.delenv("UBI_VERIFY_CHANNEL_INDEX", raising=False)
    monkeypatch.delenv("UBI_VERIFY_ACCOUNT_NAME", raising=False)
    monkeypatch.setenv("CLAIM_DEV_MOCK_VERIFY", "false")
    vc = UbiVerifyClient()
    ch1, name1 = await vc.select_verify_channel()
    ch2, name2 = await vc.select_verify_channel()
    assert ch1 != ch2
    assert {(ch1, name1), (ch2, name2)} == {("acc_1_jp", "ChannelOneVerifyID"), ("acc_2_tw", "ChannelTwoVerifyID")}

    # 2. 驗證僅查詢綁定的單一通道，且正確解析真實 Ubisoft API state="PendingReceivedInvite" 與 pid 欄位
    p1.client.get.reset_mock()
    p2.client.get.reset_mock()
    friends_resp = MagicMock()
    friends_resp.status_code = 200
    friends_resp.json.return_value = {
        "groupId": "e0c1adae-4abd-41d6-8bc4-8f29e8ed52be",
        "friends": [
            {
                "isFavorite": False,
                "lastModified": "2026-12-12T07:35:09.037Z",
                "nickname": "",
                "pid": "34b2cfb5-d99a-490c-b1aa-61e0aa3796af",
                "state": "PendingReceivedInvite",
            }
        ],
    }
    p2.client.get = AsyncMock(return_value=friends_resp)
    assert await vc.is_friend_request_pending("34b2cfb5-d99a-490c-b1aa-61e0aa3796af", channel_id="acc_2_tw") is True
    p2.client.get.assert_awaited_once()
    p1.client.get.assert_not_awaited()

    # 3. 手動設定 UBI_VERIFY_CHANNEL_INDEX=-1 -> 優先鎖定最後一條通道 (acc_2_tw)
    monkeypatch.setenv("UBI_VERIFY_CHANNEL_INDEX", "-1")
    assert client.get_verify_channel_provider() is p2
    ch_pinned, name_pinned = await vc.select_verify_channel()
    assert (ch_pinned, name_pinned) == ("acc_2_tw", "ChannelTwoVerifyID")

    # 4. UBI_VERIFY_DEDICATE_CHANNEL=true 時，主查詢池 Round-Robin 應排除 acc_2_tw
    monkeypatch.setenv("UBI_VERIFY_DEDICATE_CHANNEL", "true")
    p1.get_player_stats = AsyncMock(
        return_value=PlayerStats(profile_id="target-1", username="TargetAgent", platform=Platform.UPLAY)
    )
    p2.get_player_stats = AsyncMock(side_effect=AssertionError("Dedicated verify channel must not be queried"))
    res_stats = await client._query_upstream_player_stats("TargetAgent", Platform.UPLAY)
    assert res_stats.username == "TargetAgent"
    p1.get_player_stats.assert_awaited_once()

    # 5. CLAIM_DEV_MOCK_VERIFY=true 時跳過真實 Friends API（必須明確 allow_dev_mock=True）
    monkeypatch.setenv("CLAIM_DEV_MOCK_VERIFY", "true")
    assert await vc.is_friend_request_pending("any-pid", channel_id="acc_2_tw", allow_dev_mock=True) is True
    assert await vc.decline_friend_request("any-pid", channel_id="acc_2_tw", allow_dev_mock=True) is True

    # 6. Ubisoft 服務異常時，前端僅收到友善訊息，不可洩漏 /auth 或空殼小號等內部字眼
    monkeypatch.setenv("CLAIM_DEV_MOCK_VERIFY", "false")
    monkeypatch.setenv("CLAIM_MAX_PROFILES_PER_USER", "1")
    await cache_db.upsert_discord_user("dc-err-1", "ErrUser", guild_id="111222333")
    from src.core.discord_auth import sign_payload
    from src.providers.ubi_provider import UbisoftAuthError

    cookie_err = sign_payload({"uid": "dc-err-1", "gid": "111222333"}, ttl_seconds=3600)
    monkeypatch.setattr(
        client,
        "get_player_stats",
        AsyncMock(side_effect=UbisoftAuthError("請前往 /auth 重新登入空殼小號")),
    )
    with TestClient(app) as tc:
        tc.cookies.set(SESSION_COOKIE_NAME, cookie_err)
        r_err = tc.post("/api/claim/start", json={"username": "AnyAgent"}, headers={"Host": "localhost:8000"})
        assert r_err.status_code == 503
        detail = r_err.json()["detail"]
        assert detail == "目前 Ubisoft 驗證服務暫時異常，請稍後再試"
        assert "/auth" not in detail
        assert "空殼" not in detail

        # 7. CLAIM_DEV_MOCK_VERIFY=true 在正式網域 Host 下必須被強制忽略（不可跳過真實驗證）
        monkeypatch.setenv("CLAIM_DEV_MOCK_VERIFY", "true")
        r_prod_host = tc.post("/api/claim/start", json={"username": "LocalDevAgent"}, headers={"Host": "shd-audit1.com"})
        assert r_prod_host.status_code == 503

        # 8. CLAIM_DEV_MOCK_VERIFY=true 在 localhost 下放行，且每帳號最多綁定 1 個檔案 (CLAIM_MAX_PROFILES_PER_USER=1)
        r_mock_start = tc.post(
            "/api/claim/start",
            json={"username": "LocalDevAgent", "platform": "uplay"},
            headers={"Host": "localhost:8000"},
        )
        assert r_mock_start.status_code == 200
        mock_data = r_mock_start.json()
        assert mock_data["challenge"]["ubi_profile_id"] == "dev-mock-localdevagent"
        assert mock_data["verify_account_name"] == "DevMock_Verify_01"

        r_mock_verify = tc.post(
            "/api/claim/verify",
            json={"ubi_profile_id": "dev-mock-localdevagent"},
            headers={"Host": "localhost:8000"},
        )
        assert r_mock_verify.status_code == 200
        assert r_mock_verify.json()["verified"] is True

        # 同一帳號嘗試綁定第 2 個檔案 -> 403 拒絕
        r_second = tc.post(
            "/api/claim/start",
            json={"username": "SecondAgent", "platform": "uplay"},
            headers={"Host": "localhost:8000"},
        )
        assert r_second.status_code == 403
        assert "最多僅能綁定 1 個" in r_second.json()["detail"]
