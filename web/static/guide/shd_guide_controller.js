/**
 * SHD-Audit Tactical Guide Desktop Controller (v3.2 Tactical Assist)
 * - Strictly desktop-only (>= 1024px): zero config fetch, zero WebP preload, zero RAF on mobile/small screens
 * - Uses SHDGuideRenderer directly from ./shd_guide_widget.js
 * - Header: KESTREL // 紅隼 or WARDEN // 守望 + 2 compact outfit toggles (Agent / Outfit) + Collapse
 * - Dynamic single-agent audit summary + contextual quick-assist buttons (Idle vs Result) + portrait click tips
 */
import { SHDGuideRenderer } from './shd_guide_widget.js?v=3.4';

const STORAGE_COLLAPSED = 'shd_guide_collapsed';
const STORAGE_AGENT = 'shd_guide_agent';
const STORAGE_SIZE = 'shd_guide_size';
const CONFIG_URL = '/static/guide/guide_config.json?v=3.4';
const ASSET_BASE_URL = '/static/guide';
const AGENT_ORDER = ['female_plain', 'female_assault', 'male_plain', 'male_assault'];
const SIZE_ORDER = ['S', 'M', 'L', 'XL'];
const SIZE_PRESETS = {
    S: { width: 260, height: 330 },
    M: { width: 320, height: 405 },
    L: { width: 370, height: 470 },
    XL: { width: 420, height: 535 },
};
const VALID_STATUSES = new Set(['IDLE', 'SCANNING', 'CLEAN', 'WATCH', 'SUSP', 'ANNA_ALERT']);

const AGENT_FALLBACK_META = {
    female_plain: { codename: 'Kestrel', codenameZh: '紅隼', outfitZh: '便衣', outfitEn: 'Plain', label: '紅隼（便衣）', labelEn: 'Kestrel (Plainclothes)', voiceGroup: 'kestrel' },
    female_assault: { codename: 'Kestrel', codenameZh: '紅隼', outfitZh: '突擊', outfitEn: 'Assault', label: '紅隼（突擊）', labelEn: 'Kestrel (Assault)', voiceGroup: 'kestrel' },
    male_plain: { codename: 'Warden', codenameZh: '守望', outfitZh: '便衣', outfitEn: 'Plain', label: '守望（便衣）', labelEn: 'Warden (Plainclothes)', voiceGroup: 'warden' },
    male_assault: { codename: 'Warden', codenameZh: '守望', outfitZh: '突擊', outfitEn: 'Assault', label: '守望（突擊）', labelEn: 'Warden (Assault)', voiceGroup: 'warden' },
};

const PRACTICAL_TIPS = [
    {
        zh: '提示：Xbox ID 含空白可直接貼上查詢，系統會保留空格。',
        en: 'Tip: Xbox IDs with spaces can be pasted directly; spacing is preserved.',
    },
    {
        zh: '提示：終局判定採跨角色帳號總時數，不以單一角色等級為準。',
        en: 'Tip: Endgame checks use cross-character total playtime, not slot level.',
    },
    {
        zh: '提示：戰績每 4 小時自動更新快取，亦可手動點擊「更新最新戰績」。',
        en: 'Tip: Stats cache updates every 4h, or click Refresh for live data.',
    },
    {
        zh: '提示：「批次掃描」支援多行名單貼上，並可勾選 2 位特工 1v1 對照。',
        en: 'Tip: Batch Scan supports multi-line paste and 1v1 agent comparison.',
    },
    {
        zh: '提示：按下鍵盤「/」鍵可隨時快速聚焦特工 ID 輸入框。',
        en: 'Tip: Press "/" anytime to focus the Agent ID search input.',
    },
];

function isEnLang() {
    return Boolean(window.SHD_I18N && typeof window.SHD_I18N.isEn === 'function' && window.SHD_I18N.isEn());
}

function readStorage(key, fallback) {
    try {
        const v = localStorage.getItem(key);
        return v !== null ? v : fallback;
    } catch (_) {
        return fallback;
    }
}

function writeStorage(key, value) {
    try {
        localStorage.setItem(key, value);
    } catch (_) {}
}

async function copyTextToClipboard(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
        return true;
    }
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand('copy');
    document.body.removeChild(ta);
    return ok;
}

class SHDGuideController {
    constructor() {
        this.mq = window.matchMedia('(min-width: 1024px)');
        this.root = document.getElementById('shd-guide-root');
        this.panel = document.getElementById('shd-guide-panel');
        this.fab = document.getElementById('shd-guide-fab');
        this.canvas = document.getElementById('shd-guide-canvas');
        this.hitbox = document.getElementById('shd-guide-hitbox');
        this.speechEl = document.getElementById('shd-guide-speech');
        this.prefixEl = document.getElementById('shd-guide-prefix');
        this.dotEl = document.getElementById('shd-guide-dot');
        this.barEl = document.getElementById('shd-guide-bar');
        this.roleBtn = document.getElementById('shd-guide-toggle-role');
        this.outfitBtn = document.getElementById('shd-guide-toggle-outfit');
        this.sizeBtn = document.getElementById('shd-guide-toggle-size');
        this.collapseBtn = document.getElementById('shd-guide-collapse-btn');

        this.actionsIdleEl = document.getElementById('shd-guide-actions-idle');
        this.actionsResultEl = document.getElementById('shd-guide-actions-result');
        this.btnHotLoot = document.getElementById('shd-guide-btn-loot');
        this.btnCriteria = document.getElementById('shd-guide-btn-criteria');
        this.btnBatch = document.getElementById('shd-guide-btn-batch');
        this.btnExplain = document.getElementById('shd-guide-btn-explain');
        this.btnCopy = document.getElementById('shd-guide-btn-copy');
        this.btnNext = document.getElementById('shd-guide-btn-next');

        this.config = null;
        this.configPromise = null;
        this.renderer = null;
        this.isStarting = false;

        const savedAgent = readStorage(STORAGE_AGENT, 'female_plain');
        this.agentId = AGENT_ORDER.includes(savedAgent) ? savedAgent : 'female_plain';
        this.collapsed = readStorage(STORAGE_COLLAPSED, '0') === '1';

        const savedSize = readStorage(STORAGE_SIZE, '');
        const defaultSize = window.innerWidth >= 1440 ? 'M' : 'S';
        this.sizeKey = SIZE_ORDER.includes(savedSize) ? savedSize : defaultSize;

        this.currentStatusKey = 'IDLE';
        this.currentReport = null;
        this.customSpeechResolver = null;
        this._tempSpeechTimer = null;
        this._tipIndex = 0;
        this.pendingTalkMs = 0;

        if (!this.root || !this.panel || !this.fab || !this.canvas) return;

        this._bindEvents();
        this._applyCanvasSize();
        this._updateHeaderControls();
        this._updateActionBarState();
        this._updateDialogueUI();
        this._syncViewport();
    }

    _bindEvents() {
        if (this.collapseBtn) {
            this.collapseBtn.addEventListener('click', () => this.setCollapsed(true));
        }
        if (this.fab) {
            this.fab.addEventListener('click', () => this.setCollapsed(false));
        }
        if (this.roleBtn) {
            this.roleBtn.addEventListener('click', () => this.toggleRole());
        }
        if (this.outfitBtn) {
            this.outfitBtn.addEventListener('click', () => this.toggleOutfit());
        }
        if (this.sizeBtn) {
            this.sizeBtn.addEventListener('click', () => this.cycleSize());
        }
        if (this.hitbox) {
            this.hitbox.addEventListener('click', () => this.showNextTip());
        }
        if (this.btnHotLoot) {
            this.btnHotLoot.addEventListener('click', () => this.announceHotLoot());
        }
        if (this.btnExplain) {
            this.btnExplain.addEventListener('click', () => this.explainCurrentResult());
        }
        if (this.btnCopy) {
            this.btnCopy.addEventListener('click', () => this.copyCurrentSummary());
        }
        if (this.btnNext) {
            this.btnNext.addEventListener('click', () => this.focusNextSearch());
        }

        const onMqChange = () => this._syncViewport();
        if (typeof this.mq.addEventListener === 'function') {
            this.mq.addEventListener('change', onMqChange);
        } else if (typeof this.mq.addListener === 'function') {
            this.mq.addListener(onMqChange);
        }

        window.addEventListener('shd:langchange', () => this.syncLanguage());
    }

    _isDesktop() {
        return Boolean(this.mq && this.mq.matches);
    }

    _getAgentMeta(agentId) {
        const fromCfg = this.config && this.config.agents && this.config.agents[agentId];
        return fromCfg || AGENT_FALLBACK_META[agentId] || AGENT_FALLBACK_META.female_plain;
    }

    _resolveConfigDialogue(statusKey) {
        if (!this.config || !this.config.dialogues) return '';
        const meta = this._getAgentMeta(this.agentId);
        const voiceGroup = meta.voiceGroup || 'kestrel';
        const groupMap = this.config.dialogues[voiceGroup] || this.config.dialogues.kestrel;
        if (!groupMap) return '';
        const entry = groupMap[statusKey] || groupMap.IDLE;
        if (!entry) return '';
        const lang = isEnLang() ? 'en' : 'zh';
        return entry[lang] || entry.zh || '';
    }

    _syncViewport() {
        if (!this.root) return;
        if (!this._isDesktop()) {
            this.root.classList.add('hidden');
            this._destroyRenderer();
            return;
        }
        this.root.classList.remove('hidden');
        this._applyCollapsedUI();
        if (!this.collapsed) {
            this._ensureRenderer();
        } else {
            this._destroyRenderer();
        }
    }

    _applyCollapsedUI() {
        if (!this.panel || !this.fab) return;
        if (this.collapsed) {
            this.panel.classList.add('hidden');
            this.fab.classList.remove('hidden');
            this.fab.setAttribute('aria-expanded', 'false');
        } else {
            this.fab.classList.add('hidden');
            this.panel.classList.remove('hidden');
            this.fab.setAttribute('aria-expanded', 'true');
        }
    }

    async _loadConfig() {
        if (this.config) return this.config;
        if (!this.configPromise) {
            this.configPromise = fetch(CONFIG_URL)
                .then((res) => {
                    if (!res.ok) throw new Error(`HTTP ${res.status}`);
                    return res.json();
                })
                .then((cfg) => {
                    this.config = cfg;
                    this._updateHeaderControls();
                    this._updateDialogueUI();
                    return cfg;
                })
                .catch((err) => {
                    this.configPromise = null;
                    console.warn('[SHDGuide] Failed to load guide_config.json:', err);
                    return null;
                });
        }
        return this.configPromise;
    }

    async _ensureRenderer() {
        if (!this._isDesktop() || this.collapsed || this.renderer || this.isStarting) return;
        this.isStarting = true;
        try {
            const cfg = await this._loadConfig();
            if (!cfg || !this._isDesktop() || this.collapsed) return;

            const renderer = new SHDGuideRenderer(this.canvas, cfg, {
                assetBaseUrl: ASSET_BASE_URL,
                assetVersion: '3.4',
                agentId: this.agentId,
            });
            this.renderer = renderer;
            renderer.setAuditStatus(this.currentStatusKey);
            await renderer.start();

            if (!this._isDesktop() || this.collapsed || this.renderer !== renderer) {
                renderer.destroy();
                if (this.renderer === renderer) this.renderer = null;
                return;
            }

            renderer.resize();
            if (this.pendingTalkMs > 0) {
                const ms = this.pendingTalkMs;
                this.pendingTalkMs = 0;
                renderer.startTalking(ms);
            }
            this._updateDialogueUI();
        } finally {
            this.isStarting = false;
        }
    }

    _destroyRenderer() {
        if (this.renderer) {
            try {
                this.renderer.destroy();
            } catch (_) {}
            this.renderer = null;
        }
    }

    setCollapsed(collapsed) {
        this.collapsed = Boolean(collapsed);
        writeStorage(STORAGE_COLLAPSED, this.collapsed ? '1' : '0');
        if (!this._isDesktop()) return;
        this._applyCollapsedUI();
        if (this.collapsed) {
            this._destroyRenderer();
        } else {
            this._ensureRenderer();
        }
    }

    async setAgent(agentId) {
        if (!AGENT_ORDER.includes(agentId)) return;
        this.agentId = agentId;
        writeStorage(STORAGE_AGENT, agentId);
        this._updateHeaderControls();
        this._updateDialogueUI();
        if (this.renderer) {
            await this.renderer.setAgent(agentId);
        }
    }

    setSize(sizeKey) {
        if (!SIZE_ORDER.includes(sizeKey)) return;
        this.sizeKey = sizeKey;
        writeStorage(STORAGE_SIZE, sizeKey);
        this._applyCanvasSize();
        this._updateHeaderControls();
    }

    cycleSize() {
        const idx = SIZE_ORDER.indexOf(this.sizeKey);
        const next = SIZE_ORDER[(idx + 1) % SIZE_ORDER.length];
        this.setSize(next);
    }

    _applyCanvasSize() {
        const preset = SIZE_PRESETS[this.sizeKey] || SIZE_PRESETS.M;
        if (this.panel) {
            this.panel.setAttribute('data-guide-size', this.sizeKey);
        }
        if (this.canvas) {
            this.canvas.style.width = `${preset.width}px`;
            this.canvas.style.height = `${preset.height}px`;
        }
        if (this.barEl) {
            this.barEl.style.width = `${preset.width}px`;
        }
        if (this.renderer) {
            this.renderer.resize();
        }
    }

    toggleRole() {
        const isFemale = this.agentId.startsWith('female_');
        const outfit = this.agentId.endsWith('_assault') ? 'assault' : 'plain';
        return this.setAgent(`${isFemale ? 'male' : 'female'}_${outfit}`);
    }

    toggleOutfit() {
        const role = this.agentId.startsWith('female_') ? 'female' : 'male';
        const isAssault = this.agentId.endsWith('_assault');
        return this.setAgent(`${role}_${isAssault ? 'plain' : 'assault'}`);
    }

    _clearTempSpeech() {
        if (this._tempSpeechTimer) {
            clearTimeout(this._tempSpeechTimer);
            this._tempSpeechTimer = null;
        }
    }

    _setTemporarySpeech(text, durationMs = 2200) {
        this._clearTempSpeech();
        if (this.speechEl) this.speechEl.textContent = text;
        this._tempSpeechTimer = setTimeout(() => {
            this._tempSpeechTimer = null;
            this._updateDialogueUI();
        }, durationMs);
    }

    _talk(ms = 2200) {
        if (this.renderer) {
            this.renderer.startTalking(ms);
        } else if (this._isDesktop() && !this.collapsed) {
            this.pendingTalkMs = ms;
        }
    }

    setAuditStatus(statusKey, options = {}) {
        const normalized = VALID_STATUSES.has(statusKey) ? statusKey : 'IDLE';
        this.currentStatusKey = normalized;
        if (normalized === 'IDLE' || normalized === 'SCANNING') {
            this.currentReport = null;
            this.customSpeechResolver = null;
        }
        this._clearTempSpeech();

        if (this.renderer) {
            this.renderer.setAuditStatus(normalized);
            if (options.talkMs && options.talkMs > 0) {
                this.renderer.startTalking(options.talkMs);
            } else if (options.talkMs === 0) {
                this.renderer.stopTalking();
            }
        } else if (options.talkMs && options.talkMs > 0 && this._isDesktop() && !this.collapsed) {
            this.pendingTalkMs = options.talkMs;
        }

        this._updateActionBarState();
        this._updateDialogueUI();
    }

    setAuditReport(report, options = {}) {
        if (!report || !report.player) {
            this.setAuditStatus('IDLE', options);
            return;
        }
        const sc = report.scoring || { risk_level: 'CLEAN', total_score: 0, tracks: [], filter_tags: [] };
        const vr = report.verified_record || null;
        const isAnna = Boolean(options.annaActive) || (typeof window.isAnnaActive === 'function' && window.isAnnaActive());
        const riskLevel = String(sc.risk_level || 'CLEAN').toUpperCase();
        const vrType = vr ? String(vr.record_type || '').toLowerCase() : '';

        let statusKey = 'CLEAN';
        let talkMs = 2200;
        if (isAnna || riskLevel === 'HIGH_RISK' || vrType === 'confirmed_cheater') {
            statusKey = 'ANNA_ALERT';
            talkMs = 2600;
        } else if (riskLevel === 'SUSPICIOUS' || vrType === 'cheater_companion') {
            statusKey = 'SUSP';
            talkMs = 2600;
        } else if (vrType === 'verified_clean') {
            statusKey = 'CLEAN';
            talkMs = 2200;
        } else if (riskLevel === 'WATCHLIST' || vrType === 'watchlist') {
            statusKey = 'WATCH';
            talkMs = 2200;
        }

        this.currentStatusKey = statusKey;
        this.currentReport = report;
        this.customSpeechResolver = () => this._buildReportSummaryText(report);
        this._clearTempSpeech();

        if (this.renderer) {
            this.renderer.setAuditStatus(statusKey);
            if (options.talk !== false) {
                this.renderer.startTalking(talkMs);
            }
        } else if (options.talk !== false && this._isDesktop() && !this.collapsed) {
            this.pendingTalkMs = talkMs;
        }

        this._updateActionBarState();
        this._updateDialogueUI();
    }

    _extractTriggeredLabels(report) {
        const sc = report.scoring || {};
        const labels = [];
        const i18n = window.SHD_I18N;

        (sc.filter_tags || []).forEach((tag) => {
            const loc = i18n ? i18n.localizeFilterTag(tag) : { badge_text: tag.badge_text };
            if (loc && loc.badge_text) labels.push(loc.badge_text);
        });

        (sc.tracks || []).forEach((trk) => {
            if (Number(trk.score || 0) > 0) {
                const loc = i18n ? i18n.localizeTrack(trk) : { name: trk.name };
                if (loc && loc.name) labels.push(loc.name);
            }
        });

        return Array.from(new Set(labels));
    }

    _buildReportSummaryText(report) {
        const en = isEnLang();
        const p = report.player || {};
        const sc = report.scoring || {};
        const hours = Number(p.total_playtime_hours || 0).toFixed(1);
        const riskLevel = String(sc.risk_level || 'CLEAN').toUpperCase();
        const triggered = this._extractTriggeredLabels(report);

        const riskZh = {
            CLEAN: '正常',
            WATCHLIST: '觀察',
            SUSPICIOUS: '可疑',
            HIGH_RISK: '高危',
        };

        if (triggered.length > 0) {
            const topItems = triggered.slice(0, 2).join(en ? ', ' : '、');
            return en
                ? `${hours}h total | ${riskLevel}. Flagged: ${topItems}.`
                : `總時數 ${hours}h｜${riskZh[riskLevel] || riskLevel}，觸發：${topItems}。`;
        }

        const styleTags = Array.isArray(report.playstyle_tags) ? report.playstyle_tags : [];
        const mainTag = styleTags.find((t) => t && t.code !== 'ROGUE_AGENT_REDACTED');
        if (mainTag) {
            const locTag = window.SHD_I18N ? window.SHD_I18N.localizePlaystyleTag(mainTag) : { label: mainTag.label };
            const titleText = (locTag && locTag.label) ? locTag.label : '';
            if (titleText) {
                return en
                    ? `${hours}h total | ${riskLevel}. Passed; title: ${titleText}.`
                    : `總時數 ${hours}h｜${riskZh[riskLevel] || '正常'}，指標通過；稱號：${titleText}。`;
            }
        }

        return en
            ? `${hours}h total | ${riskLevel}. All metrics within normal range.`
            : `總時數 ${hours}h｜${riskZh[riskLevel] || '正常'}，各項數據通過。`;
    }

    announceHotLoot() {
        const en = isEnLang();
        const data = typeof window.getTargetedLootData === 'function' ? window.getTargetedLootData() : null;
        if (!data || !data.available) {
            this._talk(1600);
            this._setTemporarySpeech(
                en ? 'Targeted loot data not loaded yet.' : '今日掉落資料尚未載入完成。',
                2400
            );
            return;
        }

        const missions = Array.isArray(data.missions) ? data.missions : [];
        const caches = Array.isArray(data.caches) ? data.caches : [];
        const metaMissions = missions.filter((m) => m && (m.is_meta || m.is_priority));
        const pickMissions = (metaMissions.length > 0 ? metaMissions : missions).slice(0, 2);

        const mParts = pickMissions.map((m) => {
            const mName = en ? m.mission_en : (m.mission_zh || m.mission_en);
            const lName = en ? m.loot_en : (m.loot_zh || m.loot_en);
            return `${mName}→${lName}`;
        });

        const metaCaches = caches.filter((c) => c && (c.is_meta || c.is_priority));
        const pickCache = (metaCaches.length > 0 ? metaCaches[0] : caches[0]) || null;
        const cName = pickCache ? (en ? pickCache.loot_en : (pickCache.loot_zh || pickCache.loot_en)) : '';

        let msg = '';
        if (en) {
            msg = `Hot Loot: ${mParts.join(' / ')}${cName ? ` | Cache: ${cName}` : ''}`;
        } else {
            msg = `今日熱門：${mParts.join('／')}${cName ? `；箱子：${cName}` : ''}`;
        }

        this._talk(2400);
        this._setTemporarySpeech(msg, 4800);
    }

    explainCurrentResult() {
        const en = isEnLang();
        if (!this.currentReport) return;
        const sc = this.currentReport.scoring || {};
        const tracks = (sc.tracks || []).slice().sort((a, b) => Number(b.score || 0) - Number(a.score || 0));
        const topTrack = tracks.find((t) => Number(t.score || 0) > 0);
        const filterTags = sc.filter_tags || [];
        const i18n = window.SHD_I18N;

        let msg = '';
        if (topTrack) {
            const loc = i18n ? i18n.localizeTrack(topTrack) : { name: topTrack.name, indicator: topTrack.indicator_value };
            const tagHint = filterTags.length > 0
                ? (i18n ? i18n.localizeFilterTag(filterTags[0]).badge_text : filterTags[0].badge_text)
                : '';
            msg = en
                ? `Primary driver: ${loc.name} (${loc.indicator}, ${Number(topTrack.score).toFixed(0)}/${Number(topTrack.max_score).toFixed(0)})${tagHint ? ` · ${tagHint}` : ''}.`
                : `主要觸發「${loc.name}」（${loc.indicator}，${Number(topTrack.score).toFixed(0)}/${Number(topTrack.max_score).toFixed(0)} 分）${tagHint ? `；${tagHint}` : ''}。`;
        } else if (filterTags.length > 0) {
            const locTag = i18n ? i18n.localizeFilterTag(filterTags[0]) : { badge_text: filterTags[0].badge_text };
            msg = en
                ? `Flagged by pre-filter: ${locTag.badge_text}.`
                : `觸發前置過濾項目：${locTag.badge_text}。`;
        } else {
            msg = en
                ? 'All 4 audit tracks and pre-filters are below alert thresholds.'
                : '四項判斷標準與前置過濾均低於警戒門檻，無異常特徵。';
        }

        this._talk(2400);
        this._setTemporarySpeech(msg, 5000);
    }

    async copyCurrentSummary() {
        if (!this.currentReport || !this.currentReport.player) return;
        const en = isEnLang();
        const p = this.currentReport.player;
        const sc = this.currentReport.scoring || {};
        const plat = String(p.platform || 'uplay').toUpperCase();
        const hours = Number(p.total_playtime_hours || 0).toFixed(1);
        const score = Number(sc.total_score || 0).toFixed(1);
        const risk = String(sc.risk_level || 'CLEAN').toUpperCase();
        const triggered = this._extractTriggeredLabels(this.currentReport);

        const text = en
            ? `[SHD-Audit] ${p.username} (${plat}) | ${hours}h | Risk: ${risk} (${score}/100)${triggered.length ? ` | Flags: ${triggered.join(', ')}` : ' | No anomalies'}`
            : `[SHD-Audit] ${p.username} (${plat})｜總時數 ${hours}h｜風險評級：${risk} (${score}/100)${triggered.length ? `｜觸發項目：${triggered.join('、')}` : '｜無異常項目'}`;

        try {
            await copyTextToClipboard(text);
            this._talk(1100);
            this._setTemporarySpeech(en ? 'Copied summary to clipboard.' : '已複製至剪貼簿。', 2200);
        } catch (_) {
            this._setTemporarySpeech(en ? 'Clipboard copy failed.' : '複製失敗，請手動複製。', 2200);
        }
    }

    focusNextSearch() {
        window.scrollTo({ top: 0, behavior: 'smooth' });
        const input = document.getElementById('username');
        if (input) {
            setTimeout(() => {
                input.focus();
                if (typeof input.select === 'function') input.select();
            }, 220);
        }
    }

    showNextTip() {
        const en = isEnLang();
        const tip = PRACTICAL_TIPS[this._tipIndex % PRACTICAL_TIPS.length];
        this._tipIndex = (this._tipIndex + 1) % PRACTICAL_TIPS.length;
        this._talk(2000);
        this._setTemporarySpeech(en ? tip.en : tip.zh, 4200);
    }

    syncLanguage() {
        this._updateHeaderControls();
        this._updateActionBarState();
        this._updateDialogueUI();
    }

    _updateHeaderControls() {
        const en = isEnLang();
        const meta = this._getAgentMeta(this.agentId);

        if (this.roleBtn) {
            this.roleBtn.textContent = en ? meta.codename : meta.codenameZh;
            this.roleBtn.title = en ? 'Switch Agent (Kestrel / Warden)' : '切換特工（紅隼 / 守望）';
        }
        if (this.outfitBtn) {
            this.outfitBtn.textContent = en ? meta.outfitEn : meta.outfitZh;
            this.outfitBtn.title = en ? 'Switch Outfit (Plain / Assault)' : '切換服裝（便衣 / 突擊）';
        }
        if (this.sizeBtn) {
            this.sizeBtn.textContent = this.sizeKey;
            this.sizeBtn.title = en
                ? `Cycle guide size (${this.sizeKey})`
                : `切換導覽角尺寸（目前：${this.sizeKey}）`;
        }
        if (this.collapseBtn) {
            const label = en ? 'Collapse Tactical Guide' : '收合戰術導覽角';
            this.collapseBtn.title = label;
            this.collapseBtn.setAttribute('aria-label', label);
        }
        if (this.fab) {
            const label = en ? 'Expand Tactical Guide' : '展開戰術導覽角';
            this.fab.title = label;
            this.fab.setAttribute('aria-label', label);
        }
    }

    _updateActionBarState() {
        const en = isEnLang();
        const hasResult = Boolean(this.currentReport && this.currentReport.player);

        if (this.actionsIdleEl) this.actionsIdleEl.classList.toggle('hidden', hasResult);
        if (this.actionsResultEl) this.actionsResultEl.classList.toggle('hidden', !hasResult);

        if (this.btnHotLoot) this.btnHotLoot.textContent = en ? 'Hot Loot' : '今日熱門';
        if (this.btnCriteria) this.btnCriteria.textContent = en ? 'Criteria' : '判斷標準';
        if (this.btnBatch) this.btnBatch.textContent = en ? 'Batch' : '批次掃描';
        if (this.btnExplain) this.btnExplain.textContent = en ? 'Explain' : '異常解讀';
        if (this.btnCopy) this.btnCopy.textContent = en ? 'Copy' : '複製摘要';
        if (this.btnNext) this.btnNext.textContent = en ? 'Next' : '查下一位';
    }

    _resolveVisualMode() {
        if (this.currentStatusKey === 'ANNA_ALERT' || this.currentStatusKey === 'SUSP') return 'rogue';
        if (this.currentStatusKey === 'SCANNING') return 'scan';
        return 'shd';
    }

    _updateDialogueUI() {
        const mode = this._resolveVisualMode();
        const meta = this._getAgentMeta(this.agentId);

        if (this.barEl) this.barEl.setAttribute('data-guide-mode', mode);
        if (this.fab) this.fab.setAttribute('data-guide-mode', mode);
        if (this.dotEl) this.dotEl.setAttribute('data-guide-mode', mode);
        if (this.prefixEl) {
            this.prefixEl.textContent = `${meta.codename.toUpperCase()} // ${meta.codenameZh}`;
        }
        if (this.speechEl && !this._tempSpeechTimer) {
            if (typeof this.customSpeechResolver === 'function') {
                this.speechEl.textContent = this.customSpeechResolver();
            } else {
                const line = this._resolveConfigDialogue(this.currentStatusKey);
                if (line) this.speechEl.textContent = line;
            }
        }
    }
}

function initSHDGuide() {
    if (window.SHDGuide) return;
    const ctrl = new SHDGuideController();
    ctrl.syncLanguage();
    window.SHDGuide = {
        setAuditStatus: (statusKey, options) => ctrl.setAuditStatus(statusKey, options),
        setAuditReport: (report, options) => ctrl.setAuditReport(report, options),
        setAgent: (agentId) => ctrl.setAgent(agentId),
        setSize: (sizeKey) => ctrl.setSize(sizeKey),
        setCollapsed: (collapsed) => ctrl.setCollapsed(collapsed),
        syncLanguage: () => ctrl.syncLanguage(),
    };
}

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initSHDGuide);
} else {
    initSHDGuide();
}
