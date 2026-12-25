"""
SHD-Audit 雙模式戰報圖卡（完整戰報卡 / 特工名片卡）與頭像代理測試
"""

import json
from pathlib import Path
import shutil
import subprocess
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
import pytest

from web.app import app


ROOT = Path(__file__).resolve().parent.parent
AGENT_CARD_JS = ROOT / "web" / "static" / "agent_card.js"
I18N_JS = ROOT / "web" / "static" / "i18n.js"
BASE_HTML = ROOT / "web" / "templates" / "base.html"


def _run_node_eval(js_code: str) -> dict:
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js not installed in test environment")
    script = f"const mod = require({json.dumps(str(AGENT_CARD_JS))});\n{js_code}"
    proc = subprocess.run(
        [node_bin, "-e", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return json.loads(proc.stdout.strip())


def test_agent_card_highlights_and_zero_fallback():
    res = _run_node_eval("""
    const veteran = mod.selectCareerHighlights({
        black_tusk_kills: 12000,
        true_sons_kills: 45000,
        outcasts_kills: 8000,
        hyenas_kills: 15000,
        rogue_kills: 180,
        pvp_kills: 240,
        dz_playtime_hours: 120.5,
        skill_kills: 18000,
        burn_kills: 3000,
        headshot_kills: 5000,
        npc_kills: 80000,
        bounties_completed: 20,
        items_looted: 5000,
        shd_level: 40,
    }, false);

    const zeroPlayer = mod.selectCareerHighlights({
        black_tusk_kills: 0,
        true_sons_kills: 0,
        outcasts_kills: 0,
        hyenas_kills: 0,
        rogue_kills: 0,
        pvp_kills: 0,
        dz_playtime_hours: 0,
        skill_kills: 0,
        headshot_kills: 0,
        bounties_completed: 0,
        items_looted: 0,
        shd_level: 0,
    }, true);

    const partialZero = mod.selectCareerHighlights({
        black_tusk_kills: 100,
        true_sons_kills: 0,
        outcasts_kills: 0,
        hyenas_kills: 0,
        rogue_kills: 0,
        pvp_kills: 0,
        dz_playtime_hours: 0,
        skill_kills: 0,
        headshot_kills: 0,
        npc_kills: 200,
        bounties_completed: 0,
        items_looted: 42,
        shd_level: 10,
    }, false);

    console.log(JSON.stringify({ veteran, zeroPlayer, partialZero }));
    """)

    vet = res["veteran"]
    assert len(vet) == 3
    assert vet[0]["key"] == "top_faction"
    assert vet[0]["value"] == "真實之子"
    assert vet[0]["isFallback"] is False
    # 確認第 2、3 格為非零亮點
    assert all(not h["isFallback"] for h in vet[1:])
    assert vet[1]["key"] in ("dz_rogue", "skill_status")

    zp = res["zeroPlayer"]
    assert len(zp) == 3
    assert zp[0]["value"] == "No Records"
    assert zp[0]["isFallback"] is True
    assert zp[1]["isFallback"] is True
    assert zp[2]["isFallback"] is True

    pz = res["partialZero"]
    assert pz[0]["value"] == "黑色獠牙"
    # 非零項目 (items_looted=42) 必優先於零值項目被挑出，且副標顯示拾取比而非 SHD Lv.
    assert pz[1]["key"] == "loot"
    assert pz[1]["isFallback"] is False
    assert pz[1]["label"] == "拾取戰利品"
    assert "SHD Lv." not in pz[1]["sub"]
    assert pz[1]["sub"] == "拾取比 21.0%"

    bounty_hl = _run_node_eval("""
    console.log(JSON.stringify({
        zh: mod.selectCareerHighlights({ bounties_completed: 883, bounties_per_hour: 1.77 }, false),
        en: mod.selectCareerHighlights({ bounties_completed: 883, bounties_per_hour: 1.77 }, true)
    }));
    """)
    assert bounty_hl["zh"][1]["label"] == "懸賞任務"
    assert bounty_hl["zh"][1]["value"] == "883 場"
    assert bounty_hl["zh"][1]["sub"] == "1.77 /h"
    assert bounty_hl["en"][1]["label"] == "Bounties"
    assert bounty_hl["en"][1]["value"] == "883 Runs"


def test_radar_clamping_low_playtime_and_svg_no_nan():
    res = _run_node_eval("""
    const clampTests = [
        mod.clamp0100(-50),
        mod.clamp0100(180),
        mod.clamp0100(NaN),
        mod.clamp0100(Infinity),
        mod.clamp0100(null),
        mod.clamp0100(63.7),
    ];

    const lowTimeReport = {
        player: {
            total_playtime_hours: 4.5,
            critical_hit_rate: 999, // 測試超過上限夾限
            real_hs_hit_rate: -5,   // 測試負值夾限
            kills_per_hour: NaN,
            items_looted: 0,
            bounties_completed: 0,
            dz_playtime_hours: 0,
            dz_level: 0,
            rogue_kills: 0,
        },
        population_pr: null,
    };
    const lowRadar = mod.computeRadarAxes(lowTimeReport, false);
    const lowSvg = mod.buildRadarSvg(lowRadar.axes);

    const prReport = {
        player: {
            total_playtime_hours: 450,
            critical_hit_rate: 18.5,
            real_hs_hit_rate: 22.0,
            kills_per_hour: 130,
            items_looted: 12000,
            bounties_completed: 350,
            dz_playtime_hours: 45,
            dz_level: 50,
            rogue_kills: 25,
        },
        population_pr: {
            sample_size: 250,
            metrics: [
                { key: 'real_hs_hit_rate', pr: 88 },
                { key: 'kills_per_hour', pr: 74 },
                { key: 'xp_per_hour', pr: 66 },
            ],
        },
    };
    const prRadar = mod.computeRadarAxes(prReport, true);
    const prSvg = mod.buildRadarSvg(prRadar.axes);

    console.log(JSON.stringify({ clampTests, lowRadar, lowSvg, prRadar, prSvg }));
    """)

    assert res["clampTests"] == [0, 100, 0, 0, 0, 64]

    low_radar = res["lowRadar"]
    assert low_radar["hasPrBaseline"] is False
    assert low_radar["isLowPlaytime"] is True
    assert len(low_radar["axes"]) == 6
    for ax in low_radar["axes"]:
        assert 0 <= ax["value"] <= 100
    assert "<svg" in res["lowSvg"]
    assert "NaN" not in res["lowSvg"]

    pr_radar = res["prRadar"]
    assert pr_radar["isLowPlaytime"] is False
    assert len(pr_radar["axes"]) == 6
    assert [ax["key"] for ax in pr_radar["axes"]] == [
        "crit", "headshot", "clear", "experience", "activity", "mastery"
    ]
    for ax in pr_radar["axes"]:
        assert 0 <= ax["value"] <= 100
    assert "<svg" in res["prSvg"]
    assert "width:100%;height:auto;max-width:none;display:block;" in res["prSvg"]
    assert "NaN" not in res["prSvg"]

    archetypes = _run_node_eval("""
    const zeroHr = mod.computeRadarAxes({
        player: { total_playtime_hours: 0, npc_kills: 0 },
    }, false);
    const novice = mod.computeRadarAxes({
        player: {
            total_playtime_hours: 15,
            commendation_score: 300,
            npc_kills: 1500,
            critical_hit_rate: 12.0,
            real_hs_hit_rate: 8.0,
            headshot_kills: 150,
            kills_per_hour: 60,
            xp_per_hour: 400000,
            bounties_per_hour: 0.2,
            items_looted_per_hour: 15,
        },
    }, false);
    const pureGunVeteran = mod.computeRadarAxes({
        player: {
            total_playtime_hours: 1600,
            commendation_score: 4200,
            npc_kills: 200000,
            black_tusk_kills: 55000,
            critical_hit_rate: 48.0,
            real_hs_hit_rate: 16.0,
            headshot_kills: 32000,
            skill_kills: 0,
            dz_playtime_hours: 0,
            pvp_kills: 0,
            kills_per_hour: 210,
            xp_per_hour: 2100000,
            bounties_per_hour: 1.5,
            items_looted_per_hour: 65,
        },
    }, false);
    const skillMaster = mod.computeRadarAxes({
        player: {
            total_playtime_hours: 500,
            commendation_score: 2500,
            npc_kills: 40000,
            skill_kills: 16000,
            burn_kills: 4000,
            kills_per_hour: 150,
            xp_per_hour: 1500000,
        },
    }, true);
    console.log(JSON.stringify({ zeroHr, novice, pureGunVeteran, skillMaster }));
    """)
    assert all(a["value"] == 0 for a in archetypes["zeroHr"]["axes"])
    novice_vals = [a["value"] for a in archetypes["novice"]["axes"]]
    vet_map = {a["key"]: a["value"] for a in archetypes["pureGunVeteran"]["axes"]}
    skill_map = {a["key"]: a["value"] for a in archetypes["skillMaster"]["axes"]}
    # 活躍玩家不塌縮至 0（維持視覺底線 >= 14），且資深老手面積明顯大於新手
    assert all(v >= 14 for v in novice_vals)
    assert sum(vet_map.values()) > sum(novice_vals) + 150
    # 純槍械老玩家即使 0 技能擊殺與 0 暗區，仍可憑派系擊殺在戰術專精拿滿分
    assert vet_map["mastery"] == 100
    assert vet_map["experience"] >= 90
    # 電工玩家在戰術專精同樣拿滿分
    assert skill_map["mastery"] == 100

    kpis_zh = _run_node_eval("""
    console.log(JSON.stringify({
        zh: mod.buildAgentCardKpis({ total_playtime_hours: 100, critical_hit_rate: 15, real_hs_hit_rate: 11.05 }, false),
        en: mod.buildAgentCardKpis({ total_playtime_hours: 100, critical_hit_rate: 15, real_hs_hit_rate: 11.05 }, true)
    }));
    """)
    assert kpis_zh["zh"][0]["label"] == "總遊玩時數"
    assert kpis_zh["zh"][2]["sub"] == "爆頭率 11.05%"
    assert kpis_zh["en"][2]["sub"] == "HS Rate 11.05%"


def test_title_priority_and_mode_normalization():
    res = _run_node_eval("""
    const sorted = mod.sortTitlesCustomFirst([
        { code: 'TAG_A', label: 'Regular A', is_custom: false },
        { code: 'CUSTOM_1', label: 'Custom 1', is_custom: true },
        { code: 'TAG_B', label: 'Regular B', is_custom: false },
        { code: 'CUSTOM_2', label: 'Custom 2', is_custom: true },
    ]);
    const modes = [
        mod.normalizeReportMode('full'),
        mod.normalizeReportMode('agent_card'),
        mod.normalizeReportMode('unknown'),
        mod.normalizeReportMode(null),
    ];
    console.log(JSON.stringify({ sorted, modes }));
    """)
    labels = [t["label"] for t in res["sorted"]]
    assert labels == ["Custom 1", "Custom 2", "Regular A", "Regular B"]
    assert res["modes"] == ["full", "agent_card", "full", "full"]


def test_avatar_proxy_and_modal_markup():
    client = TestClient(app)

    # 無效 profile_id 回傳 404（防止 SSRF）
    r_bad = client.get("/api/avatar/not-a-valid-uuid!")
    assert r_bad.status_code == 404

    # 有效 profile_id 代理成功回傳 PNG
    fake_png = b"\x89PNG\r\n\x1a\nfake"
    with patch("web.routes.fetch_avatar_bytes", new=AsyncMock(return_value=fake_png)):
        r_ok = client.get("/api/avatar/11111111-2222-3333-4444-555555555555")
    assert r_ok.status_code == 200
    assert r_ok.headers["content-type"].startswith("image/png")
    assert r_ok.content == fake_png

    # 頭像抓取失敗回傳 404 讓前端優雅退回 SHD 徽章
    with patch("web.routes.fetch_avatar_bytes", new=AsyncMock(return_value=None)):
        r_miss = client.get("/api/avatar/11111111-2222-3333-4444-555555555555")
    assert r_miss.status_code == 404

    # 確認首頁 HTML 包含雙模式切換按鈕與最新快取版本號
    home = client.get("/")
    assert home.status_code == 200
    assert "btn-png-mode-full" in home.text
    assert "btn-png-mode-card" in home.text
    import re
    assert re.search(r"/static/agent_card\.js\?v=[0-9a-f]{10}", home.text)
    assert re.search(r"/static/i18n\.js\?v=[0-9a-f]{10}", home.text)
    assert "index.tip_body_hits" in home.text

    i18n_text = I18N_JS.read_text(encoding="utf-8")
    assert "'index.png_mode_full': '📋 完整戰報卡'" in i18n_text
    assert "'index.png_mode_card': '🪪 特工名片卡'" in i18n_text
    assert "'index.png_mode_full': '📋 Full Report'" in i18n_text
    assert "'index.png_mode_card': '🪪 Agent Card'" in i18n_text
    assert "'index.tip_body_hits':" in i18n_text


def test_filter_tag_en_coverage():
    """確認 FILTER_TAG_EN 涵蓋所有後端 FilterFlag 且不含中文字元"""
    import re

    txt = I18N_JS.read_text(encoding="utf-8")
    m = re.search(r"const FILTER_TAG_EN = \{(.*?)\n    \};", txt, re.S)
    assert m
    block = m.group(1)
    for flag in (
        "TOXIC_DZ_PVE_FILTERED",
        "DATA_INTEGRITY_ANOMALY",
        "HEADSHOT_RATE_CHEATER",
        "EXTREME_XP_ANOMALY",
        "SKILL_HIT_INFLATION",
        "WHITELIST_OVERRIDE",
        "LOW_PLAYTIME_EXEMPT",
        "LOW_PLAYTIME_WATCHLIST",
        "AFK_KILL_FARM",
    ):
        assert f"{flag}:" in block, f"Missing FILTER_TAG_EN entry: {flag}"
    assert not re.search(r"[\u4e00-\u9fff]", block)
