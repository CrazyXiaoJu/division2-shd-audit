"""以合成資料檢查公開 JSON、綁定畫面與評分設定。"""

import copy
import json
from pathlib import Path
import re
import shutil
import subprocess

import pytest

from src.core.scoring import AuditScorer
from src.providers.mock_provider import MockProvider
from web.routes import _sanitize_public_report_payload

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("field", ["stats", "Statscards"])
def test_public_metrics_preserve_scalar_values_only(field):
    url = "https://stats.example.invalid/profiles/sample/stats"
    metric = {"value": "12345"}
    extra = {"private": "SYNTHETIC_NESTED_MARKER"}
    data = {
        "stats": {"SumNpcKills": metric, "AnotherStat": {"value": extra}},
        "Statscards": [
            {"statName": "SumNpcKills", **metric},
            {"statName": "AnotherStat", "value": extra, "category": [extra]},
        ],
    }
    payload = {"player": {"raw_data": {url: {field: data[field]}}}}
    result = _sanitize_public_report_payload(payload)
    assert result["raw_api_data"] == result["player"]["raw_data"]
    assert "12345" in json.dumps(result["raw_api_data"])
    assert "SYNTHETIC_NESTED_MARKER" not in json.dumps(result)


@pytest.mark.parametrize("invalid", ["tier_type", "missing_score", "tier_order", "risk_order"])
def test_bad_rule_rejected_before_write(tmp_path, invalid):
    path = tmp_path / "weights.yaml"
    shutil.copyfile(ROOT / "config" / "weights.yaml", path)
    scorer = AuditScorer(str(path))
    before = path.read_bytes()
    old = copy.deepcopy(scorer.get_weights())
    updated = copy.deepcopy(old)
    tiers = updated["tracks"]["track4_real_pvp"]["tiers"]
    if invalid == "tier_type":
        tiers[0] = "incomplete"
    elif invalid == "missing_score":
        del tiers[0]["score"]
    elif invalid == "tier_order":
        tiers.reverse()
    else:
        updated["risk_levels"]["clean_lt"] = 50.0

    player = MockProvider.MOCK_DATABASE["case_clean"].model_copy(deep=True)
    score = scorer.score_player(player).total_score
    with pytest.raises(ValueError):
        scorer.update_weights(updated)
    assert path.read_bytes() == before
    assert scorer.get_weights() == old
    assert scorer.score_player(player).total_score == score


def test_claim_refreshes_displayed_and_copied_json():
    node = shutil.which("node")
    if not node:
        pytest.skip("需要 Node.js")
    html = (ROOT / "web/templates/index.html").read_text(encoding="utf-8")

    def js_function(name):
        match = re.search(rf"^    (?:async )?function {name}\(.*?^    \}}", html, re.M | re.S)
        assert match, name
        return match.group(0)

    script = js_function("verifyClaimChallenge") + "\n" + js_function("copyRawJson") + """
const _activeClaimPid = 'sample';
const currentReport = {player: {profile_id: 'sample'}, claim_status: {is_claimed: false}};
const output = {textContent: JSON.stringify(currentReport, null, 2)};
const document = {getElementById: id => id === 'raw-json-output' ? output : {classList: {add() {}}}};
let copied = '';
const navigator = {clipboard: {writeText: async s => {copied = s}}};
const window = {SHD_DISCORD_AUTH: {refresh: async () => {}, state: {user: {discord_user_id: 'FAKE_OWNER'}}}};
const fetch = async () => ({ok: true, json: async () => ({verified: true, claimed_profile: {}})});
const noop = () => {};
const _tr = noop, showToast = noop, _setClaimFeedback = noop, syncInlineBindButtons = noop;
const closeClaimModal = noop, openInlineStylePanelForProfile = noop;
(async () => {
    await verifyClaimChallenge();
    copyRawJson();
    console.log(JSON.stringify([output.textContent, copied]));
})();
"""
    result = subprocess.run(
        [node, "-e", script], capture_output=True, text=True, encoding="utf-8", check=True
    )
    shown, copied = json.loads(result.stdout)
    assert json.loads(shown)["claim_status"]["is_claimed"] is True
    assert shown == copied
    assert "FAKE_OWNER" not in copied
