"""
FastAPI 路由模組 (web/routes.py)
處理 Web 頁面渲染與非同步 RESTful API
"""

import logging
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
import yaml

from src.analyzer.engine import AnalysisEngine
from src.core.scoring import get_scorer
from src.core.ubi_client import get_ubi_client
from src.models import Platform
from src.providers.ubi_provider import (
    CircuitBreakerError,
    PlayerNotFoundError,
    UbisoftAPIError,
    UbisoftAuthError,
)

logger = logging.getLogger("shd_audit.web.routes")

router = APIRouter()

# 模板目錄定位
BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


class AuditRequest(BaseModel):
    username: str
    platform: str = "uplay"
    mode: str = "auto"  # auto / mock / live


class WeightsUpdateRequest(BaseModel):
    yaml: str


# ==============================================================================
# 頁面路由 (HTML Pages)
# ==============================================================================

@router.get("/", response_class=HTMLResponse)
async def page_index(request: Request, u: Optional[str] = None, p: Optional[str] = "uplay"):
    """單人 ID 數據稽核頁面"""
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"active_page": "single", "init_user": u, "init_platform": p},
    )


@router.get("/batch", response_class=HTMLResponse)
async def page_batch(request: Request):
    """批次 ID 掃描與篩選頁面"""
    return templates.TemplateResponse(
        request=request,
        name="batch.html",
        context={"active_page": "batch"},
    )


@router.get("/weights", response_class=HTMLResponse)
async def page_weights(request: Request):
    """權重檢視與熱重載設定頁面"""
    return templates.TemplateResponse(
        request=request,
        name="weights.html",
        context={"active_page": "weights"},
    )


# ==============================================================================
# API 路由 (REST Endpoints)
# ==============================================================================

@router.post("/api/audit")
async def api_audit_player(req: AuditRequest):
    """單人特工戰績與四軌道異常稽核 API"""
    username = req.username.strip()
    if not username:
        raise HTTPException(status_code=400, detail="特工名稱不可為空！")

    try:
        platform_enum = Platform(req.platform.lower())
    except ValueError:
        platform_enum = Platform.UPLAY

    client = get_ubi_client()

    try:
        # 1. 查詢戰績 (傳入 mode 參數)
        player_stats = await client.get_player_stats(
            username=username,
            platform=platform_enum,
            mode=req.mode,
        )

        # 2. 快取與曾用名歷史
        cached = await client.cache_db.get_cached_player(username, platform_enum)
        is_cached = cached is not None
        cache_updated_at = cached[1] if cached else None
        nicknames = await client.cache_db.get_nickname_history(player_stats.profile_id)

        # 3. 執行分析
        report = AnalysisEngine.analyze(
            player=player_stats,
            nickname_history=nicknames,
            is_cached=is_cached,
            cache_updated_at=cache_updated_at,
        )

        return report.model_dump(mode="json")

    except PlayerNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except CircuitBreakerError as e:
        raise HTTPException(status_code=429, detail=str(e))
    except UbisoftAuthError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except UbisoftAPIError as e:
        raise HTTPException(status_code=502, detail=str(e))
    except Exception as e:
        logger.exception("查詢特工 [%s] 發生非預期例外: %s", username, e)
        raise HTTPException(status_code=500, detail=f"伺服器內部錯誤: {str(e)}")


@router.post("/api/circuit-breaker/reset")
async def api_reset_circuit_breaker():
    """手動解除熔斷狀態"""
    client = get_ubi_client()
    await client.reset_circuit_breaker()
    return {"status": "ok", "message": "熔斷保護已重設，已恢復正常連線！"}


@router.get("/api/circuit-breaker/status")
async def api_get_circuit_breaker_status():
    """查詢當前熔斷冷卻狀態"""
    client = get_ubi_client()
    auth_cb = await client.cache_db.check_circuit_breaker("auth")
    query_cb = await client.cache_db.check_circuit_breaker("query")
    return {
        "auth": {"is_locked": auth_cb is not None, "remaining_seconds": auth_cb[0] if auth_cb else 0, "reason": auth_cb[1] if auth_cb else None},
        "query": {"is_locked": query_cb is not None, "remaining_seconds": query_cb[0] if query_cb else 0, "reason": query_cb[1] if query_cb else None},
    }


@router.get("/api/weights")
async def api_get_weights():
    """獲取當前 weights.yaml 內容"""
    scorer = get_scorer()
    weights_dict = scorer.get_weights()
    yaml_text = yaml.safe_dump(weights_dict, allow_unicode=True, sort_keys=False)
    return {"yaml": yaml_text, "weights": weights_dict}


@router.post("/api/weights")
async def api_update_weights(req: WeightsUpdateRequest):
    """儲存並即時熱重載 weights.yaml"""
    try:
        parsed_yaml = yaml.safe_load(req.yaml)
        if not isinstance(parsed_yaml, dict):
            raise HTTPException(status_code=400, detail="YAML 結構必須為頂層字典物件！")

        scorer = get_scorer()
        scorer.update_weights(parsed_yaml)
        logger.info("weights.yaml 已透過 Web 介面成功更新並熱重載。")
        return {"status": "ok", "message": "權重已更新並即時套用！"}

    except yaml.YAMLError as e:
        raise HTTPException(status_code=400, detail=f"YAML 語法錯誤: {str(e)}")
    except Exception as e:
        logger.exception("更新權重失敗: %s", e)
        raise HTTPException(status_code=500, detail=str(e))
