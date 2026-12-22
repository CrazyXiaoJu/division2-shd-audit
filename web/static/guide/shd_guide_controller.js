/**
 * SHD-Audit Tactical Guide Desktop Controller (v4.1 Tactical Assist)
 * - Strictly desktop-only (>= 1024px): zero config fetch, zero WebP preload, zero RAF on mobile/small screens
 * - Uses SHDGuideRenderer directly from ./shd_guide_widget.js
 * - Information-additive contextual dialogues with Kestrel (anti-false-positive/intel) vs Warden (risk/evidence)
 * - Contextual 3-button action bar (Idle: Search Help / False-Positive Guide / Batch; Result: Read Report / Copy Discord / Report or Next)
 * - Tab micro-hints on /batch and /report pages
 */
import { SHDGuideRenderer } from './shd_guide_widget.js?v=4.7';

const STORAGE_COLLAPSED = 'shd_guide_collapsed';
const STORAGE_AGENT = 'shd_guide_agent';
const STORAGE_SIZE = 'shd_guide_size';
const CONFIG_URL = '/static/guide/guide_config.json?v=4.7';
const ASSET_BASE_URL = '/static/guide';
const AGENT_ORDER = ['female_plain', 'female_assault', 'male_plain', 'male_assault'];
const SIZE_ORDER = ['S', 'M', 'L', 'XL'];
const SIZE_PRESETS = {
    S: { width: 260, height: 330, barWidth: 290 },
    M: { width: 320, height: 405, barWidth: 350 },
    L: { width: 370, height: 470, barWidth: 400 },
    XL: { width: 420, height: 535, barWidth: 450 },
};
const VALID_STATUSES = new Set(['IDLE', 'SCANNING', 'CLEAN', 'WATCH', 'SUSP', 'ANNA_ALERT']);

const AGENT_FALLBACK_META = {
    female_plain: { codename: 'Kestrel', codenameZh: '紅隼', outfitZh: '便衣', outfitEn: 'Plainclothes', label: '紅隼（便衣）', labelEn: 'Kestrel (Plainclothes)', voiceGroup: 'kestrel' },
    female_assault: { codename: 'Kestrel', codenameZh: '紅隼', outfitZh: '突擊', outfitEn: 'Assault', label: '紅隼（突擊）', labelEn: 'Kestrel (Assault)', voiceGroup: 'kestrel' },
    male_plain: { codename: 'Warden', codenameZh: '守望', outfitZh: '便衣', outfitEn: 'Plainclothes', label: '守望（便衣）', labelEn: 'Warden (Plainclothes)', voiceGroup: 'warden' },
    male_assault: { codename: 'Warden', codenameZh: '守望', outfitZh: '突擊', outfitEn: 'Assault', label: '守望（突擊）', labelEn: 'Warden (Assault)', voiceGroup: 'warden' },
};

const PRACTICAL_TIPS = [
    {
        zh: 'XboxID有空白直接貼就好，不用自己刪',
        en: 'Xbox IDs with spaces can be pasted directly; spacing is preserved.',
    },
    {
        zh: '判定看的是跨角色帳號總時數，不是單一角色等級',
        en: 'Endgame checks use cross-character total playtime, not slot level.',
    },
    {
        zh: '戰績每4小時自動更新，覺得怪可以按「更新最新戰績」重抓',
        en: 'Stats cache updates every 4h; click Refresh for live Ubisoft data.',
    },
    {
        zh: '「整隊批次查」一行貼一個ID，還能勾2個人直接1v1對照',
        en: 'Batch Scan supports one ID per line and 1v1 agent comparison.',
    },
    {
        zh: '按鍵盤「/」可以直接跳回ID輸入框',
        en: 'Press "/" anytime to focus the Agent ID search input.',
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

function getSecondsToLootReset() {
    const now = new Date();
    const target = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(), 8, 0, 0));
    if (now.getTime() >= target.getTime()) {
        target.setUTCDate(target.getUTCDate() + 1);
    }
    return Math.max(0, Math.floor((target.getTime() - now.getTime()) / 1000));
}

class SHDGuideController {
    constructor() {
        this.mq = window.matchMedia('(min-width: 1024px)');
        this.root = document.getElementById('shd-guide-root');
        this.pageType = (this.root && this.root.getAttribute('data-guide-page')) || 'index';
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
        this.btnSearchHelp = document.getElementById('shd-guide-btn-search-help');
        this.btnFalsePos = document.getElementById('shd-guide-btn-false-pos');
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
        this.currentError = null;
        this.customSpeechResolver = null;
        this._tempSpeechTimer = null;
        this._tipIndex = 0;
        this.pendingTalkMs = 0;
        this._lastDialogueIdx = {};
        this._currentDialoguePick = null;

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
        if (this.btnSearchHelp) {
            this.btnSearchHelp.addEventListener('click', () => this.showSearchHelp());
        }
        if (this.btnFalsePos) {
            this.btnFalsePos.addEventListener('click', () => this.showFalsePositiveGuide());
        }
        if (this.btnExplain) {
            this.btnExplain.addEventListener('click', () => this.explainCurrentResult());
        }
        if (this.btnCopy) {
            this.btnCopy.addEventListener('click', () => this.copyDiscordFullReport());
        }
        if (this.btnNext) {
            this.btnNext.addEventListener('click', () => this.handleResultAction());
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

    _isWarden() {
        return this._getAgentMeta(this.agentId).voiceGroup === 'warden';
    }

    _getAgentMeta(agentId) {
        const fromCfg = this.config && this.config.agents && this.config.agents[agentId];
        return fromCfg || AGENT_FALLBACK_META[agentId] || AGENT_FALLBACK_META.female_plain;
    }

    _pickRoleText(kestrelPair, wardenPair) {
        const en = isEnLang();
        const pair = this._isWarden() ? wardenPair : kestrelPair;
        return en ? pair.en : pair.zh;
    }

    _resolveTabMicroHint() {
        if (this.pageType === 'batch') {
            return this._pickRoleText(
                {
                    zh: '一行一個ID，整隊一次貼過來就能掃',
                    en: 'Supports one ID per line for full-squad batch scans.',
                },
                {
                    zh: '整隊名單一行一個貼進來就能掃',
                    en: 'Paste one ID per line to scan the whole squad.',
                }
            );
        }
        if (this.pageType === 'report') {
            return this._pickRoleText(
                {
                    zh: '舉報前再對一次ID和平台，別填錯人',
                    en: 'Verify full Agent ID and platform before reporting.',
                },
                {
                    zh: '送出前再對一下ID跟平台，別舉報錯人',
                    en: 'Confirm exact ID and platform to prevent false reports.',
                }
            );
        }
        return '';
    }

    _resolveIdleDialogue() {
        const tabHint = this._resolveTabMicroHint();
        if (tabHint) return tabHint;

        const secToReset = getSecondsToLootReset();
        if (secToReset > 0 && secToReset < 7200) {
            return this._pickRoleText(
                {
                    zh: '目標掉落不到2小時就要重置了，刷裝前先看一下今天的圖',
                    en: 'Targeted loot resets in under 2 hours—check priority drops before farming.',
                },
                {
                    zh: '16:00目標掉落快重置了，趁換圖前確認一下要刷什麼',
                    en: 'Under 2h until 16:00 targeted loot reset—plan squad runs accordingly.',
                }
            );
        }

        return this._resolveConfigDialogue('IDLE') || this._pickRoleText(
            { zh: '輸入ID就能開查', en: 'Enter an Agent ID to begin.' },
            { zh: '等著查名單', en: 'Audit terminal on standby.' }
        );
    }

    _resolveConfigDialogue(statusKey) {
        if (!this.config) return '';
        const meta = this._getAgentMeta(this.agentId);
        const voiceGroup = meta.voiceGroup || 'kestrel';
        const lang = isEnLang() ? 'en' : 'zh';

        const pool = this.config.dialoguePools?.[voiceGroup]?.[statusKey];
        if (Array.isArray(pool) && pool.length > 0) {
            let idx;
            const pick = this._currentDialoguePick;
            if (pick && pick.voiceGroup === voiceGroup && pick.statusKey === statusKey && pick.index < pool.length) {
                idx = pick.index;
            } else {
                const cacheKey = `${voiceGroup}:${statusKey}`;
                const prevIdx = this._lastDialogueIdx[cacheKey];
                if (pool.length === 1) {
                    idx = 0;
                } else {
                    do {
                        idx = Math.floor(Math.random() * pool.length);
                    } while (idx === prevIdx);
                }
                this._lastDialogueIdx[cacheKey] = idx;
                this._currentDialoguePick = { voiceGroup, statusKey, index: idx };
            }
            const entry = pool[idx];
            if (entry) return entry[lang] || entry.zh || '';
        }

        if (!this.config.dialogues) return '';
        const groupMap = this.config.dialogues[voiceGroup] || this.config.dialogues.kestrel;
        if (!groupMap) return '';
        const entry = groupMap[statusKey] || groupMap.IDLE;
        if (!entry) return '';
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
                assetVersion: '4.7',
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
        this._currentDialoguePick = null;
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
            this.barEl.style.width = `${preset.barWidth || preset.width}px`;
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

    _setTemporarySpeech(text, durationMs = 2400) {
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
        this._currentDialoguePick = null;
        if (normalized === 'IDLE' || normalized === 'SCANNING') {
            this.currentReport = null;
            this.currentError = null;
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

    setAuditError(errorInfo = {}) {
        this.currentStatusKey = 'IDLE';
        this.currentReport = null;
        this.currentError = errorInfo;
        this.customSpeechResolver = () => this._buildErrorText(this.currentError);
        this._clearTempSpeech();

        if (this.renderer) {
            this.renderer.setAuditStatus('IDLE');
            this.renderer.startTalking(2400);
        } else if (this._isDesktop() && !this.collapsed) {
            this.pendingTalkMs = 2400;
        }

        this._updateActionBarState();
        this._updateDialogueUI();
    }

    _buildErrorText(errorInfo = {}) {
        if (errorInfo.isNotFound || errorInfo.noPlayHistory) {
            return this._pickRoleText(
                {
                    zh: '查不到戰績，看一下PC/PSN/Xbox平台有沒有選錯、XboxID空白有沒有留，還是剛改名',
                    en: 'No stats found—verify PC/PSN/Xbox platform, Xbox ID spaces, or recent rename.',
                },
                {
                    zh: '抓不到戰績，確認一下平台有沒有選對（Xbox記得保留空白），或過幾秒再試',
                    en: 'Target returned no records—check platform selection, Xbox spacing, or retry shortly.',
                }
            );
        }
        return this._pickRoleText(
            {
                zh: '連線好像卡住了，確認一下網路或等一下重整再試',
                en: 'Service or network hiccup—check connection or manually refresh in a moment.',
            },
            {
                zh: '查詢這邊卡住了，確認一下平台選擇，或稍後重新整理再試',
                en: 'Query endpoint error—verify parameters or refresh manually shortly.',
            }
        );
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
        this.currentError = null;
        this.customSpeechResolver = () => this._buildReportInsightText(report, statusKey);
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

    _hasToxicDzFilter(sc) {
        const tags = Array.isArray(sc.filter_tags) ? sc.filter_tags : [];
        return tags.some((t) => {
            const flag = String(t.flag || t.code || '').toUpperCase();
            const badge = String(t.badge_text || '');
            return flag.includes('TOXIC_DZ') || badge.includes('毒性暗區');
        });
    }

    _buildReportInsightText(report, statusKey) {
        const p = report.player || {};
        const sc = report.scoring || {};
        const hours = Number(p.total_playtime_hours || 0);
        const riskLevel = String(sc.risk_level || 'CLEAN').toUpperCase();
        const tracks = Array.isArray(sc.tracks) ? sc.tracks : [];
        const activeTracks = tracks.filter((t) => Number(t.score || 0) > 0);
        const isHighRisk = riskLevel === 'SUSPICIOUS' || riskLevel === 'HIGH_RISK' || statusKey === 'SUSP' || statusKey === 'ANNA_ALERT';

        // 1. Toxic DZ PvE filter triggered (Track 4 zeroed)
        if (this._hasToxicDzFilter(sc)) {
            return this._pickRoleText(
                {
                    zh: '看得出是PvE刷暗區怪，暗區異常權重已經歸零，不算違規',
                    en: 'PvE Toxic DZ filter active—DZ anomaly weight zeroed out to prevent false positives.',
                },
                {
                    zh: '確認是PvE暗區刷怪，依據4的權重已經歸零，不會誤判',
                    en: 'Toxic DZ PvE profile confirmed; Track 4 weight zeroed to eliminate false-positive risk.',
                }
            );
        }

        // 2. High anomaly + low hours
        if ((isHighRisk || activeTracks.length >= 2) && hours > 0 && hours < 150) {
            return this._pickRoleText(
                {
                    zh: '時數不高但關鍵數據直接破表，要小心是不是開掛新號或跨平台小號',
                    en: 'Low playtime with extreme output—watch for fresh cheat accounts or platform-switch alts.',
                },
                {
                    zh: '時數這麼短卻好幾項數字破表，八成是剛開的新號或跨平台小號',
                    en: 'Shallow hours paired with multiple anomaly peaks—likely a throwaway or alt account.',
                }
            );
        }

        // 3. Single track elevated + high hours
        if (activeTracks.length === 1 && hours >= 300) {
            return this._pickRoleText(
                {
                    zh: '只有單一項偏高但時數夠長，特定流派老手常長這樣，別光靠這一項下結論',
                    en: 'Single metric elevated on a veteran account—common for specialized builds; avoid single-stat judgment.',
                },
                {
                    zh: '只有單一項偏高，其他都正常、時數也夠，比較像特定流派玩法，別光靠這一項下定論',
                    en: 'One track elevated while others hold steady on high hours—likely build specialization, not conclusive.',
                }
            );
        }

        // 4. Clean but very low hours
        if (riskLevel === 'CLEAN' && hours < 50) {
            return this._pickRoleText(
                {
                    zh: '目前沒看到異常，不過這帳號時數還太短，數據還不太準',
                    en: 'No flags yet, though playtime sample is small—treat verdict as preliminary.',
                },
                {
                    zh: '暫時沒看到問題，但時數還不夠多，晚點再看會比較準',
                    en: 'No anomalies detected, but low playtime limits statistical confidence.',
                }
            );
        }

        // 5. General role-flavored insight
        if (isHighRisk) {
            return this._pickRoleText(
                {
                    zh: '好幾個異常一起跳出來了，有實戰錄影或隊友紀錄的話可以拿出來對一下',
                    en: 'Multiple anomaly markers align—cross-check with gameplay footage if available.',
                },
                {
                    zh: '高風險異常很明顯了，確認完ID跟平台就可以去舉報',
                    en: 'High-risk anomaly evidence confirmed—verify ID and platform before reporting.',
                }
            );
        }

        if (riskLevel === 'WATCHLIST' || statusKey === 'WATCH') {
            return this._pickRoleText(
                {
                    zh: '有幾項略高於平時，點開明細看是不是特定流派刷出來的',
                    en: 'Select metrics sit above norm—expand breakdown to check for specialized farming.',
                },
                {
                    zh: '有幾項踩在邊緣，先放著觀察，之後再回來看變化',
                    en: 'Marginal variance detected on select tracks—keep on watchlist and monitor.',
                }
            );
        }

        return this._pickRoleText(
            {
                zh: '四項都跟時數對得上，沒看到極端異常，放心組隊',
                en: 'All 4 tracks align with baseline—no extreme spikes, safe to squad up.',
            },
            {
                zh: '四項檢查都過了，數據跟時數對得上，沒看到異常',
                en: 'All 4 audit tracks passed; playtime and output distribution remain consistent.',
            }
        );
    }

    showSearchHelp() {
        this._talk(2600);
        this._setTemporarySpeech(
            this._pickRoleText(
                {
                    zh: '常見原因：①PC/PSN/Xbox平台選錯 ②XboxID空白沒留 ③剛改名或沒公開戰績，同步會慢一點',
                    en: 'Check: ① PC/PSN/Xbox platform ② Keep spaces in Xbox IDs ③ Recent rename or private stats sync delay.',
                },
                {
                    zh: '先檢查這三點：①PC/PSN/Xbox平台 ②XboxID要留空白 ③剛改名或未公開統計可能有延遲',
                    en: 'Troubleshoot: ① Verify PC/PSN/Xbox ② Preserve Xbox spaces ③ Rename or private stats sync delay.',
                }
            ),
            6200
        );
    }

    showFalsePositiveGuide() {
        this._talk(2600);
        this._setTemporarySpeech(
            this._pickRoleText(
                {
                    zh: '判讀方式：看「帳號總時數＋多項同時異常」，單靠一項紅字或功勳數不算數',
                    en: 'Cross-check total playtime × multiple flagged tracks—never convict on a single red stat or Commendation.',
                },
                {
                    zh: '判讀提醒：要看「總時數＋多項同時異常」，單靠一項紅字或功勳數不能直接下結論',
                    en: 'Rule: Combine total playtime × multi-track flags; one red metric or Commendation alone is inconclusive.',
                }
            ),
            6200
        );
    }

    explainCurrentResult() {
        if (!this.currentReport) return;
        const p = this.currentReport.player || {};
        const sc = this.currentReport.scoring || {};
        const hours = Number(p.total_playtime_hours || 0);
        const tracks = (sc.tracks || []).slice().sort((a, b) => Number(b.score || 0) - Number(a.score || 0));
        const activeTracks = tracks.filter((t) => Number(t.score || 0) > 0);
        const hasToxicDz = this._hasToxicDzFilter(sc);
        const i18n = window.SHD_I18N;

        let msg = '';
        if (hasToxicDz && activeTracks.length === 0) {
            msg = this._pickRoleText(
                {
                    zh: '暗區擊殺像是在刷PvE怪，依據4已經自動歸零，放心當正常玩家看就好',
                    en: 'DZ stats match PvE farming; Track 4 was zeroed to prevent false positives—safe to clear.',
                },
                {
                    zh: '已經把PvE暗區刷怪誤差濾掉了，這四項沒看到外掛證據',
                    en: 'Toxic DZ filter intercepted PvE farming variance; no cheat evidence across all 4 tracks.',
                }
            );
        } else if (activeTracks.length >= 2) {
            const top1 = i18n ? i18n.localizeTrack(activeTracks[0]).name : activeTracks[0].name;
            const top2 = i18n ? i18n.localizeTrack(activeTracks[1]).name : activeTracks[1].name;
            msg = this._pickRoleText(
                {
                    zh: `「${top1}」和「${top2}」同時跳紅，點開明細看清楚再決定要不要舉報`,
                    en: `Both ${top1} & ${top2} triggered—${hours < 150 ? 'paired with shallow hours, unlikely a veteran build.' : 'multi-track overlap warrants closer review.'}`,
                },
                {
                    zh: `「${top1}」跟「${top2}」同時跳紅${hours < 150 ? '，而且時數還這麼短，風險很明顯' : '，點開明細對清楚再決定要不要舉報'}`,
                    en: `Dual flags (${top1} + ${top2}) confirmed${hours < 150 ? ' with shallow hours—strong risk signal.' : '; inspect details and report if verified.'}`,
                }
            );
        } else if (activeTracks.length === 1) {
            const top1 = i18n ? i18n.localizeTrack(activeTracks[0]).name : activeTracks[0].name;
            msg = hours >= 300
                ? this._pickRoleText(
                    {
                        zh: `只有「${top1}」偏高但時數夠長，火體或爆頭專精老手常長這樣，先別急著定論`,
                        en: `Only ${top1} is elevated on a high-hour account—typical of specialized builds; stay cautious.`,
                    },
                    {
                        zh: `只有「${top1}」拉高、其他三項都正常，加上時數夠深，通常只是流派特色，別單靠這項判定`,
                        en: `Single track (${top1}) elevated while others stay normal on high hours—not enough to convict alone.`,
                    }
                )
                : this._pickRoleText(
                    {
                        zh: `只有「${top1}」偏高但時數不算長，先觀察幾場或抓隊友一起對照`,
                        en: `${top1} is elevated with moderate hours—compare via Batch Scan or monitor future runs.`,
                    },
                    {
                        zh: `目前只有「${top1}」跳紅，而且時數還不多，先放觀察，有一起打過的話對照一下手感`,
                        en: `${top1} triggered with limited hours—keep on watchlist and cross-check squadmates.`,
                    }
                );
        } else {
            msg = hours < 50
                ? this._pickRoleText(
                    {
                        zh: '四項目前沒超標，不過時數還太低，暫時還排除不了剛起的新號',
                        en: 'All 4 tracks are clear, though low total hours mean alt-account possibility remains.',
                    },
                    {
                        zh: '四項都沒亮紅燈，但時數真的太少了，多打幾場再回來看比較準',
                        en: 'No tracks flagged, but sample hours are too low for high-confidence clearance.',
                    }
                )
                : this._pickRoleText(
                    {
                        zh: '檢查都過了，輸出效率符合這個時數該有的老手水準',
                        en: 'All 4 tracks and pre-filters passed; output matches normal veteran distribution.',
                    },
                    {
                        zh: '四項數字跟時數結構完全對得上，沒看到可疑跡象',
                        en: 'Core metrics align cleanly with playtime structure—no cheat signatures detected.',
                    }
                );
        }

        if (hasToxicDz && activeTracks.length > 0) {
            msg += isEnLang() ? ' (PvE Toxic DZ filter active.)' : '（另已啟用 PvE 毒性暗區過濾）';
        }

        this._talk(2600);
        this._setTemporarySpeech(msg, 6000);
    }

    copyDiscordFullReport() {
        if (!this.currentReport || !this.currentReport.player) return;
        const en = isEnLang();
        if (typeof window.copyDiscordReport === 'function') {
            window.copyDiscordReport();
            this._talk(1400);
            this._setTemporarySpeech(
                en ? 'Full Discord report copied.' : '已複製完整Discord報告',
                2400
            );
            return;
        }
        this._setTemporarySpeech(
            en ? 'Discord report action unavailable.' : '找不到Discord報告複製功能',
            2400
        );
    }

    _shouldShowReportAction() {
        if (!this.currentReport || !this.currentReport.scoring) return false;
        const risk = String(this.currentReport.scoring.risk_level || 'CLEAN').toUpperCase();
        return risk === 'WATCHLIST' || risk === 'SUSPICIOUS' || risk === 'HIGH_RISK'
            || this.currentStatusKey === 'WATCH' || this.currentStatusKey === 'SUSP' || this.currentStatusKey === 'ANNA_ALERT';
    }

    handleResultAction() {
        if (this._shouldShowReportAction() && this.currentReport && this.currentReport.player) {
            const p = this.currentReport.player;
            const u = encodeURIComponent(p.username || '');
            const plat = encodeURIComponent(String(p.platform || 'uplay').toLowerCase());
            window.location.href = `/report?u=${u}&p=${plat}`;
            return;
        }
        this.focusNextSearch();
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
        const isIndex = this.pageType === 'single' || this.pageType === 'index';
        const hasResult = isIndex && Boolean(this.currentReport && this.currentReport.player);

        if (this.panel) {
            this.panel.setAttribute('data-guide-lang', en ? 'en' : 'zh');
        }

        if (this.actionsIdleEl) {
            this.actionsIdleEl.classList.toggle('hidden', !isIndex || hasResult);
        }
        if (this.actionsResultEl) {
            this.actionsResultEl.classList.toggle('hidden', !isIndex || !hasResult);
        }

        if (this.btnSearchHelp) this.btnSearchHelp.textContent = en ? 'Not Found?' : '查不到人？';
        if (this.btnFalsePos) this.btnFalsePos.textContent = en ? 'False Pos?' : '怕誤判怎麼看？';
        if (this.btnBatch) this.btnBatch.textContent = en ? 'Batch Scan' : '整隊批次查';
        if (this.btnExplain) this.btnExplain.textContent = en ? 'Read Report' : '判讀這份戰報';
        if (this.btnCopy) this.btnCopy.textContent = en ? 'Copy Discord' : '複製 Discord 報告';
        if (this.btnNext) {
            const showReport = this._shouldShowReportAction();
            this.btnNext.textContent = showReport
                ? (en ? 'Report Player' : '帶入舉報')
                : (en ? 'Next Agent' : '查下一位');
        }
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
            } else if (this.currentStatusKey === 'IDLE') {
                this.speechEl.textContent = this._resolveIdleDialogue();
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
        setAuditError: (errorInfo) => ctrl.setAuditError(errorInfo),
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
