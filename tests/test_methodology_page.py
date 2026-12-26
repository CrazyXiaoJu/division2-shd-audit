"""
公開 /methodology 方法論與公開模型對照附錄頁與 /weights 入口整合測試
"""

from pathlib import Path
from fastapi.testclient import TestClient

from web.app import app


def test_methodology_page_content_og_and_links():
    """確認 /methodology 回傳 200、具備專屬 OG 標籤、無句號／口徑，且 /weights 具備入口卡片。"""
    with TestClient(app) as tc:
        resp = tc.get("/methodology")
        assert resp.status_code == 200
        html = resp.text

        # 專屬 OG 與 Twitter 分享卡片標籤
        assert 'property="og:title" content="SHD-Audit 方法論與公開模型對照附錄"' in html
        assert 'property="og:description" content="以白話說明兩套公開評估工具的計算方式差異與1,150位玩家實測結果"' in html
        assert 'name="twitter:title" content="SHD-Audit 方法論與公開模型對照附錄"' in html
        assert 'name="twitter:description" content="以白話說明兩套公開評估工具的計算方式差異與1,150位玩家實測結果"' in html

        # 頁面白話重點、版面寬度與公開技術來源
        assert "1分鐘白話重點" in html
        assert "min(94vw, 1080px)" in html
        assert "Confirmed Cheater" in html
        assert "系統自動標記（Confirmed Cheater）" in html
        assert "兩套工具的運作方式對照" in html
        assert "1,150位玩家實測對照表" in html
        assert "給開發者：原始欄位名稱、模型細節與公開來源對照" in html
        assert "alexanderthegreat96/isac-ml-anti-cheat" in html
        assert "internal/statsprocessor/format.go" in html
        assert "alexanderthegreat96/isac-ml" in html
        assert "返回/weights計分規則" in html

        # 模板本身與 <main> 內文無全形句號「。」與「口徑」
        repo_root = Path(__file__).resolve().parent.parent
        tpl_text = (repo_root / "web/templates/methodology.html").read_text(encoding="utf-8")
        assert "。" not in tpl_text
        assert "口徑" not in tpl_text
        main_start = html.find("<main")
        main_end = html.find("</main>")
        assert main_start != -1 and main_end != -1
        assert "。" not in html[main_start:main_end]

        # /weights 具備 /methodology 明顯入口卡片，首頁不放此連結
        r_weights = tc.get("/weights")
        assert r_weights.status_code == 200
        assert 'href="/methodology"' in r_weights.text
        assert "方法論與公開模型對照附錄" in r_weights.text

        r_home = tc.get("/")
        assert r_home.status_code == 200
        assert 'href="/methodology"' not in r_home.text
