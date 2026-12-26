"""
動態乾淨基準 API (/api/baseline/summary) 與 PNG 匯出第 3 分頁「重點解讀卡 / Key Insights」測試
"""

import json
import os
from pathlib import Path

from fastapi.testclient import TestClient

from web.app import app
import web.routes as routes_mod

REQUIRED_METRICS = (
    "total_playtime_hours",
    "kills_per_hour",
    "headshots_per_hour",
    "real_hs_hit_rate",
    "bs_to_hs_ratio",
    "items_looted_per_hour",
)


def test_baseline_summary_fallback_when_file_missing(monkeypatch, tmp_path: Path):
    missing = tmp_path / "does_not_exist.json"
    monkeypatch.setattr(routes_mod, "_CLEAN_BASELINE_PATH", missing)
    monkeypatch.setattr(routes_mod, "_CLEAN_BASELINE_CACHE", {"sig": None, "payload": None})

    with TestClient(app) as tc:
        resp = tc.get("/api/baseline/summary")
        assert resp.status_code == 200
        data = resp.json()
        assert data["source"] == "fallback"
        assert data["sample_count"] > 0
        assert data["generated_at_utc"]
        for k in REQUIRED_METRICS:
            assert k in data["metrics"]
            for stat_k in ("median", "mad", "p99"):
                assert stat_k in data["metrics"][k]
        # 不含任何玩家識別資訊
        raw_str = json.dumps(data)
        assert "profile_id" not in raw_str
        assert "username" not in raw_str


def test_baseline_summary_live_and_mtime_hot_reload(monkeypatch, tmp_path: Path):
    target = tmp_path / "shd_clean_baseline.json"
    payload1 = {
        "sample_count": 951,
        "generated_at_utc": "2026-12-26T00:00:00+00:00",
        "metrics": {
            k: {"median": 100.0, "mad": 20.0, "p99": 300.0}
            for k in REQUIRED_METRICS
        },
    }
    target.write_text(json.dumps(payload1), encoding="utf-8")
    monkeypatch.setattr(routes_mod, "_CLEAN_BASELINE_PATH", target)
    monkeypatch.setattr(routes_mod, "_CLEAN_BASELINE_CACHE", {"sig": None, "payload": None})

    with TestClient(app) as tc:
        r1 = tc.get("/api/baseline/summary")
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["source"] == "live"
        assert d1["sample_count"] == 951

        # 原子替換檔案（模擬每日排程更新），確認免重啟自動熱重載
        payload2 = dict(payload1)
        payload2["sample_count"] = 1024
        payload2["generated_at_utc"] = "2026-12-27T03:00:00+00:00"
        tmp_f = target.with_name(target.name + ".tmp")
        tmp_f.write_text(json.dumps(payload2), encoding="utf-8")
        os.replace(tmp_f, target)

        r2 = tc.get("/api/baseline/summary")
        assert r2.status_code == 200
        d2 = r2.json()
        assert d2["source"] == "live"
        assert d2["sample_count"] == 1024
        assert d2["generated_at_utc"] == "2026-12-27T03:00:00+00:00"


def test_index_has_third_png_tab_and_i18n_keys():
    repo_root = Path(__file__).resolve().parent.parent
    with TestClient(app) as tc:
        resp = tc.get("/")
        assert resp.status_code == 200
        html = resp.text
        assert 'id="btn-png-mode-insights"' in html
        assert 'data-i18n="index.png_mode_insights"' in html
        assert "_renderKeyInsightsPng" in html
        assert "/api/baseline/summary" in html
        assert "SHD-Audit 重點解讀卡" in html

    i18n_js = (repo_root / "web/static/i18n.js").read_text(encoding="utf-8")
    assert "'index.png_mode_insights': '📊 重點解讀卡'" in i18n_js
    assert "'index.png_mode_insights': '📊 Key Insights'" in i18n_js

    agent_js = (repo_root / "web/static/agent_card.js").read_text(encoding="utf-8")
    assert "if (mode === 'key_insights') return 'key_insights';" in agent_js
