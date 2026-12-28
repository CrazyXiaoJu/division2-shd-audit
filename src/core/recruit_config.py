"""
可開源通用版 /recruit YAML 設定載入器 (src/core/recruit_config.py)

設計原則：
- 完全獨立於任何未公開偵測模組與內部資料表
- eligibility（平台 / 最低總時數 / 近期活躍天數）為前後端共用單一來源
- reward_note 預設留空；兩欄皆空時 has_reward=False，前端不渲染任何獎勵區塊
- roles 名額由 YAML 動態驅動：quota <= 0 自動隱藏，total_quota 為啟用角色加總
- survey_questions 支援站長自由增刪改順序（single | multi | text），空陣列自動隱藏
- 頂部摘要文字由 roles + pending_limit + eligibility 自動組字，零硬編碼
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PRIVATE_RECRUIT_CONFIG_PATH = PROJECT_ROOT / "config" / "recruit.yaml"
DEFAULT_RECRUIT_CONFIG_PATH = PROJECT_ROOT / "config" / "recruit.example.yaml"

PLATFORM_LABELS_ZH: Dict[str, str] = {
    "uplay": "PC（Ubisoft Connect）",
    "psn": "PSN",
    "xbl": "Xbox",
}
PLATFORM_LABELS_EN: Dict[str, str] = {
    "uplay": "PC (Ubisoft Connect)",
    "psn": "PSN",
    "xbl": "Xbox",
}

_FALLBACK_ROLES: List[Dict[str, Any]] = [
    {"id": "dps", "code": "ALL_RED_DPS", "short": {"zh-TW": "全火輸出", "en": "All-Red DPS"}, "label": {"zh-TW": "全火輸出", "en": "All-Red DPS"}, "quota": 4},
    {"id": "sniper", "code": "HEADHUNTER_SNIPER", "short": {"zh-TW": "獵頭／狙擊流", "en": "Headhunter / Sniper"}, "label": {"zh-TW": "獵頭／狙擊流", "en": "Headhunter / Sniper"}, "quota": 4},
    {"id": "healer_cc", "code": "HEALER_CC_SUPPORT", "short": {"zh-TW": "奶媽／控場輔助", "en": "Healer / CC Support"}, "label": {"zh-TW": "奶媽／控場輔助", "en": "Healer / CC Support"}, "quota": 3},
    {"id": "skill", "code": "SKILL_DPS", "short": {"zh-TW": "電工／技能輸出", "en": "Skill DPS"}, "label": {"zh-TW": "電工／技能輸出", "en": "Skill DPS"}, "quota": 2},
    {"id": "flex", "code": "FLEX_MULTI", "short": {"zh-TW": "多流派切換／全能位", "en": "Flex / Multi-Build"}, "label": {"zh-TW": "多流派切換／全能位", "en": "Flex / Multi-Build"}, "quota": 3},
]


def resolve_recruit_config_path(raw_path: Optional[str] = None) -> Path:
    """解析設定檔路徑：顯式參數/環境變數 > config/recruit.yaml > config/recruit.example.yaml。"""
    candidate = str(raw_path or "").strip()
    if candidate:
        p = Path(candidate)
        return p if p.is_absolute() else PROJECT_ROOT / p
    if PRIVATE_RECRUIT_CONFIG_PATH.exists():
        return PRIVATE_RECRUIT_CONFIG_PATH
    return DEFAULT_RECRUIT_CONFIG_PATH


def _clean_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    return str(value).strip()


def _extract_bilingual(value: Any, fallback_zh: str = "", fallback_en: str = "") -> Dict[str, str]:
    """支援 {zh-TW, en} 物件或純字串。"""
    if isinstance(value, dict):
        zh = _clean_str(value.get("zh-TW") or value.get("zh"), fallback_zh)
        en = _clean_str(value.get("en"), fallback_en or zh)
        return {"zh-TW": zh, "en": en}
    s = _clean_str(value, fallback_zh)
    return {"zh-TW": s, "en": _clean_str(fallback_en, s)}


def format_platform_summary(allowed_platforms: List[str]) -> Dict[str, str]:
    if not allowed_platforms:
        return {"zh-TW": "全平台開放", "en": "All platforms"}
    zh_list = [PLATFORM_LABELS_ZH.get(p, p.upper()) for p in allowed_platforms]
    en_list = [PLATFORM_LABELS_EN.get(p, p.upper()) for p in allowed_platforms]
    return {
        "zh-TW": " / ".join(zh_list),
        "en": " / ".join(en_list),
    }


def _normalize_eligibility(raw_elig: Any) -> Dict[str, Any]:
    elig = raw_elig if isinstance(raw_elig, dict) else {}
    raw_plats = elig.get("allowed_platforms", ["uplay"])
    allowed_platforms: List[str] = []
    if isinstance(raw_plats, list):
        for p in raw_plats:
            clean_p = _clean_str(p).lower()
            if clean_p and clean_p not in allowed_platforms:
                allowed_platforms.append(clean_p)
    elif isinstance(raw_plats, str) and raw_plats.strip():
        for p in raw_plats.split(","):
            clean_p = _clean_str(p).lower()
            if clean_p and clean_p not in allowed_platforms:
                allowed_platforms.append(clean_p)

    try:
        min_total_hours = max(0.0, float(elig.get("min_total_hours", 100)))
    except (TypeError, ValueError):
        min_total_hours = 100.0

    try:
        recent_active_days = max(0, int(elig.get("recent_active_days", 30)))
    except (TypeError, ValueError):
        recent_active_days = 30

    plat_sum = format_platform_summary(allowed_platforms)
    hours_zh = f"{int(min_total_hours) if min_total_hours.is_integer() else min_total_hours} 小時以上" if min_total_hours > 0 else "時數不限"
    hours_en = f"{int(min_total_hours) if min_total_hours.is_integer() else min_total_hours}h+" if min_total_hours > 0 else "No playtime minimum"
    active_zh = f"近 {recent_active_days} 天內活躍" if recent_active_days > 0 else "近期活躍不限"
    active_en = f"active within {recent_active_days}d" if recent_active_days > 0 else "no recent-activity limit"

    return {
        "allowed_platforms": allowed_platforms,
        "min_total_hours": min_total_hours,
        "recent_active_days": recent_active_days,
        "platform_label_zh": plat_sum["zh-TW"],
        "platform_label_en": plat_sum["en"],
        "hours_label_zh": hours_zh,
        "hours_label_en": hours_en,
        "active_label_zh": active_zh,
        "active_label_en": active_en,
    }


def _normalize_roles(raw_roles: Any) -> List[Dict[str, Any]]:
    source = raw_roles if isinstance(raw_roles, list) and len(raw_roles) > 0 else _FALLBACK_ROLES
    active_roles: List[Dict[str, Any]] = []
    for item in source:
        if not isinstance(item, dict):
            continue
        try:
            quota = int(item.get("quota", 0))
        except (TypeError, ValueError):
            quota = 0
        if quota <= 0:
            continue
        role_id = _clean_str(item.get("id") or item.get("key") or item.get("code")).lower()
        code = _clean_str(item.get("code") or role_id).upper()
        if not code:
            continue

        short_obj = _extract_bilingual(
            item.get("short"),
            fallback_zh=_clean_str(item.get("short_zh"), code),
            fallback_en=_clean_str(item.get("short_en"), code),
        )
        label_obj = _extract_bilingual(
            item.get("label"),
            fallback_zh=_clean_str(item.get("label_zh"), short_obj["zh-TW"]),
            fallback_en=_clean_str(item.get("label_en"), short_obj["en"]),
        )
        active_roles.append({
            "id": role_id or code.lower(),
            "key": role_id or code.lower(),
            "code": code,
            "short": short_obj,
            "label": label_obj,
            "short_zh": short_obj["zh-TW"],
            "short_en": short_obj["en"],
            "label_zh": label_obj["zh-TW"],
            "label_en": label_obj["en"],
            "quota": quota,
        })
    return active_roles


def _normalize_survey_questions(raw_questions: Any, raw_legacy_weekly: Any = None, raw_legacy_modes: Any = None) -> List[Dict[str, Any]]:
    """
    正規化動態調查題目陣列。
    - 明確給 survey_questions: [] 時回傳空陣列（全部隱藏）
    - 若未提供 survey_questions 鍵，才相容舊版 weekly_commitments / modes
    """
    if isinstance(raw_questions, list):
        out: List[Dict[str, Any]] = []
        for idx, q in enumerate(raw_questions):
            if not isinstance(q, dict):
                continue
            q_id = _clean_str(q.get("id"), f"q_{idx + 1}")
            q_type = _clean_str(q.get("type"), "single").lower()
            if q_type not in ("single", "multi", "text"):
                q_type = "single"
            required = bool(q.get("required", False))
            try:
                min_select = max(0, int(q.get("min_select", 1 if (q_type == "multi" and required) else 0)))
            except (TypeError, ValueError):
                min_select = 1 if (q_type == "multi" and required) else 0

            label_obj = _extract_bilingual(q.get("label"), fallback_zh=q_id, fallback_en=q_id)
            placeholder_obj = _extract_bilingual(q.get("placeholder"), fallback_zh="", fallback_en="")

            options: List[Dict[str, Any]] = []
            if q_type in ("single", "multi"):
                raw_opts = q.get("options")
                if not isinstance(raw_opts, list) or len(raw_opts) == 0:
                    # 選擇題沒有任何選項時自動隱藏
                    continue
                for opt in raw_opts:
                    if not isinstance(opt, dict):
                        continue
                    val = _clean_str(opt.get("value") or opt.get("code"))
                    if not val:
                        continue
                    opt_label = _extract_bilingual(
                        opt.get("label"),
                        fallback_zh=_clean_str(opt.get("label_zh"), val),
                        fallback_en=_clean_str(opt.get("label_en"), val),
                    )
                    options.append({
                        "value": val,
                        "code": val,
                        "label": opt_label,
                        "label_zh": opt_label["zh-TW"],
                        "label_en": opt_label["en"],
                    })
                if not options:
                    continue

            out.append({
                "id": q_id,
                "type": q_type,
                "required": required,
                "min_select": min_select,
                "label": label_obj,
                "label_zh": label_obj["zh-TW"],
                "label_en": label_obj["en"],
                "placeholder": placeholder_obj,
                "placeholder_zh": placeholder_obj["zh-TW"],
                "placeholder_en": placeholder_obj["en"],
                "options": options,
            })
        return out

    # 相容舊版欄位
    fallback_out: List[Dict[str, Any]] = []
    if isinstance(raw_legacy_weekly, list) and raw_legacy_weekly:
        opts = []
        for item in raw_legacy_weekly:
            if not isinstance(item, dict):
                continue
            val = _clean_str(item.get("code") or item.get("value"))
            if not val:
                continue
            lbl = _extract_bilingual(item.get("label"), _clean_str(item.get("label_zh"), val), _clean_str(item.get("label_en"), val))
            opts.append({"value": val, "code": val, "label": lbl, "label_zh": lbl["zh-TW"], "label_en": lbl["en"]})
        if opts:
            fallback_out.append({
                "id": "weekly_commitment",
                "type": "single",
                "required": True,
                "min_select": 0,
                "label": {"zh-TW": "預估每週可上線天數（單選）", "en": "Estimated days you can play per week (choose one)"},
                "label_zh": "預估每週可上線天數（單選）",
                "label_en": "Estimated days you can play per week (choose one)",
                "placeholder": {"zh-TW": "", "en": ""},
                "placeholder_zh": "",
                "placeholder_en": "",
                "options": opts,
            })
    if isinstance(raw_legacy_modes, list) and raw_legacy_modes:
        opts = []
        for item in raw_legacy_modes:
            if not isinstance(item, dict):
                continue
            val = _clean_str(item.get("code") or item.get("value"))
            if not val:
                continue
            lbl = _extract_bilingual(item.get("label"), _clean_str(item.get("label_zh"), val), _clean_str(item.get("label_en"), val))
            opts.append({"value": val, "code": val, "label": lbl, "label_zh": lbl["zh-TW"], "label_en": lbl["en"]})
        if opts:
            fallback_out.append({
                "id": "modes",
                "type": "multi",
                "required": True,
                "min_select": 1,
                "label": {"zh-TW": "平常最常打的模式（可複選，至少選 1 項）", "en": "Modes you usually play (select at least 1)"},
                "label_zh": "平常最常打的模式（可複選，至少選 1 項）",
                "label_en": "Modes you usually play (select at least 1)",
                "placeholder": {"zh-TW": "", "en": ""},
                "placeholder_zh": "",
                "placeholder_en": "",
                "options": opts,
            })
    return fallback_out


def _normalize_rules(raw_rules: Any) -> List[Dict[str, str]]:
    if not isinstance(raw_rules, list):
        return []
    out: List[Dict[str, str]] = []
    for item in raw_rules:
        if not isinstance(item, dict):
            continue
        zh = _clean_str(item.get("zh") or item.get("zh-TW"))
        en = _clean_str(item.get("en"), zh)
        if zh or en:
            out.append({"zh": zh or en, "en": en or zh})
    return out


def _normalize_faq(raw_faq: Any) -> List[Dict[str, str]]:
    if not isinstance(raw_faq, list):
        return []
    out: List[Dict[str, str]] = []
    for item in raw_faq:
        if not isinstance(item, dict):
            continue
        q_zh = _clean_str(item.get("q_zh"))
        a_zh = _clean_str(item.get("a_zh"))
        q_en = _clean_str(item.get("q_en"), q_zh)
        a_en = _clean_str(item.get("a_en"), a_zh)
        if (q_zh and a_zh) or (q_en and a_en):
            out.append({
                "q_zh": q_zh or q_en,
                "a_zh": a_zh or a_en,
                "q_en": q_en or q_zh,
                "a_en": a_en or a_zh,
            })
    return out


def build_role_summary_zh(roles: List[Dict[str, Any]]) -> str:
    return " / ".join(f"{r['short_zh']} {r['quota']}" for r in roles)


def build_role_summary_en(roles: List[Dict[str, Any]]) -> str:
    return " / ".join(f"{r['short_en']} {r['quota']}" for r in roles)


def build_auto_subtitle(
    total_quota: int,
    pending_limit: int,
    summary_zh: str,
    summary_en: str,
    eligibility: Dict[str, Any],
) -> Dict[str, str]:
    """由 roles + pending_limit + eligibility 自動組出頂部摘要行，避免設定與文字不同步。"""
    parts_zh = [f"名額共 {total_quota} 人", f"待審上限 {pending_limit} 人"]
    if summary_zh:
        parts_zh.append(summary_zh)
    conds_zh = [eligibility["platform_label_zh"], eligibility["hours_label_zh"], eligibility["active_label_zh"]]

    parts_en = [f"{total_quota} total spots", f"{pending_limit} pending queue limit"]
    if summary_en:
        parts_en.append(summary_en)
    conds_en = [eligibility["platform_label_en"], eligibility["hours_label_en"], eligibility["active_label_en"]]

    return {
        "zh-TW": f"{'；'.join(parts_zh)}（{'・'.join(conds_zh)}）",
        "en": f"{'; '.join(parts_en)} ({' · '.join(conds_en)})",
    }


def load_recruit_config(raw_path: Optional[str] = None) -> Dict[str, Any]:
    """讀取並正規化招募設定 YAML；檔案缺失或部分欄位未填時安全套用中性預設值。"""
    cfg_path = resolve_recruit_config_path(raw_path)
    raw: Dict[str, Any] = {}
    if cfg_path.exists():
        loaded = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            raw = loaded

    yaml_enabled = bool(raw.get("enabled", False))
    status = _clean_str(raw.get("status"), "open").lower()
    if status not in ("open", "closed"):
        status = "open"

    eligibility = _normalize_eligibility(raw.get("eligibility"))
    roles = _normalize_roles(raw.get("roles"))
    total_quota = sum(int(r["quota"]) for r in roles)

    try:
        pending_limit = max(1, int(raw.get("pending_limit", 30)))
    except (TypeError, ValueError):
        pending_limit = 30

    # 支援 reward_note: { zh-TW, en } 以及相容扁平欄位
    if "reward_note" in raw:
        rn = _extract_bilingual(raw.get("reward_note"))
        reward_note_zh = rn["zh-TW"]
        reward_note_en = rn["en"]
    else:
        reward_note_zh = _clean_str(raw.get("reward_note_zh"), "")
        reward_note_en = _clean_str(raw.get("reward_note_en"), "")
    has_reward = bool(reward_note_zh or reward_note_en)

    summary_zh = build_role_summary_zh(roles)
    summary_en = build_role_summary_en(roles)
    auto_sub = build_auto_subtitle(total_quota, pending_limit, summary_zh, summary_en, eligibility)

    survey_questions = _normalize_survey_questions(
        raw.get("survey_questions") if "survey_questions" in raw else None,
        raw.get("weekly_commitments"),
        raw.get("modes"),
    )

    weekly_q = next((q for q in survey_questions if q["id"] == "weekly_commitment"), None)
    modes_q = next((q for q in survey_questions if q["id"] == "modes"), None)

    return {
        "config_path": str(cfg_path),
        "enabled": yaml_enabled,
        "status": status,
        "is_open": status == "open",
        "pending_limit": pending_limit,
        "total_quota": total_quota,
        "eligibility": eligibility,
        "role_summary_zh": summary_zh,
        "role_summary_en": summary_en,
        "badge_zh": _clean_str(raw.get("badge_zh"), "VOLUNTEER SIGNUP // FUNCTIONAL TESTING"),
        "badge_en": _clean_str(raw.get("badge_en"), "VOLUNTEER SIGNUP // FUNCTIONAL TESTING"),
        "title_zh": _clean_str(raw.get("title_zh"), "功能測試與回報志願者招募"),
        "title_en": _clean_str(raw.get("title_en"), "Feature Testing & Feedback Volunteer Signup"),
        "subtitle_zh": auto_sub["zh-TW"],
        "subtitle_en": auto_sub["en"],
        "closed_title_zh": _clean_str(raw.get("closed_title_zh"), "本次招募已額滿截止"),
        "closed_title_en": _clean_str(raw.get("closed_title_en"), "This volunteer round is now closed"),
        "closed_desc_zh": _clean_str(raw.get("closed_desc_zh"), "本梯次名額已收滿截止，感謝大家的關注與支持"),
        "closed_desc_en": _clean_str(raw.get("closed_desc_en"), "All spots for this round have been filled — thank you for your interest"),
        "reward_note": {"zh-TW": reward_note_zh, "en": reward_note_en},
        "reward_note_zh": reward_note_zh,
        "reward_note_en": reward_note_en,
        "has_reward": has_reward,
        "dm_notice_zh": _clean_str(
            raw.get("dm_notice_zh"),
            "錄取與後續聯繫通知將透過 Discord 私訊發送，請確認綁定的 Discord 帳號已開啟接收私訊與好友邀請",
        ),
        "dm_notice_en": _clean_str(
            raw.get("dm_notice_en"),
            "Approval updates and follow-up notices will be sent via Discord DM — please ensure your linked Discord account accepts DMs and friend requests",
        ),
        "platform_note_zh": eligibility["platform_label_zh"],
        "platform_note_en": eligibility["platform_label_en"],
        "rules": _normalize_rules(raw.get("rules")),
        "roles": roles,
        "role_caps_by_code": {r["code"]: r["quota"] for r in roles},
        "survey_questions": survey_questions,
        "weekly_commitments": weekly_q["options"] if weekly_q else [],
        "modes": modes_q["options"] if modes_q else [],
        "faq": _normalize_faq(raw.get("faq")),
    }
