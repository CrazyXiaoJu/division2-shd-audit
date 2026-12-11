/**
 * SHD-Audit Tactical Guide Desktop Controller (v4.1 Tactical Assist)
 * - Strictly desktop-only (>= 1024px): zero config fetch, zero WebP preload, zero RAF on mobile/small screens
 * - Uses SHDGuideRenderer directly from ./shd_guide_widget.js
 * - Information-additive contextual dialogues with Kestrel (anti-false-positive/intel) vs Warden (risk/evidence)
 * - Contextual 3-button action bar (Idle: Search Help / False-Positive Guide / Batch; Result: Read Report / Copy Discord / Report or Next)
 * - Tab micro-hints on /batch and /report pages
 */
import { SHDGuideRenderer } from './shd_guide_widget.js?v=4.1.2';

const STORAGE_COLLAPSED = 'shd_guide_collapsed';
const STORAGE_AGENT = 'shd_guide_agent';
const STORAGE_SIZE = 'shd_guide_size';
const CONFIG_URL = '/static/guide/guide_config.json?v=4.1.2';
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
        zh: 'Xbox ID 含空白可直接貼上查詢，系統會自動保留空格。',
        en: 'Xbox IDs with spaces can be pasted directly; spacing is preserved.',
    },
    {
        zh: '終局判定採跨角色帳號總時數，不以單一角色等級為準。',
        en: 'Endgame checks use cross-character total playtime, not slot level.',
    },
    {
        zh: '戰績每 4 小時自動更新快取，異常疑慮時可手動點擊「更新最新戰績」。',
        en: 'Stats cache updates every 4h; click Refresh for live Ubisoft data.',
    },
    {
        zh: '「整隊批次查」支援一行一個 ID 貼上，並可勾選 2 位特工 1v1 對照。',
        en: 'Batch Scan supports one ID per line and 1v1 agent comparison.',
    },
    {
        zh: '按下鍵盤「/」鍵可隨時快速聚焦特工 ID 輸入框。',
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
                    zh: '支援一行一個 ID 整批掃描野團。',
                    en: 'Supports one ID per line for full-squad batch scans.',
                },
                {
                    zh: '貼上多行名單即可整隊掃描野團。',
                    en: 'Paste one ID per line to scan the whole squad.',
                }
            );
        }
        if (this.pageType === 'report') {
            return this._pickRoleText(
                {
                    zh: '建議核對完整 ID 與平台避免誤報。',
                    en: 'Verify full Agent ID and platform before reporting.',
                },
                {
                    zh: '送出前請核對完整 ID 與平台避免誤報。',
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
                    zh: '目標掉落即將在 2 小時內重置，刷裝前可先確認今日配裝需求。',
                    en: 'Targeted loot resets in under 2 hours—check priority drops before farming.',
                },
                {
                    zh: '距離 16:00 目標掉落重置不到 2 小時，請留意當日配裝輪替。',
                    en: 'Under 2h until 16:00 targeted loot reset—plan squad runs accordingly.',
                }
            );
        }

        return this._resolveConfigDialogue('IDLE') || this._pickRoleText(
            { zh: '輸入特工 ID 即可開始查核。', en: 'Enter an Agent ID to begin.' },
            { zh: '稽核終端待命中。', en: 'Audit terminal on standby.' }
        );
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
                assetVersion: '4.1.2',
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
                    zh: '查無此戰績，請確認 PC/PSN/Xbox 平台別、Xbox ID 空白或是否剛改名。',
                    en: 'No stats found—verify PC/PSN/Xbox platform, Xbox ID spaces, or recent rename.',
                },
                {
                    zh: '目標未回傳戰績，建議核對平台切換、Xbox 空白保留或稍後重試。',
                    en: 'Target returned no records—check platform selection, Xbox spacing, or retry shortly.',
                }
            );
        }
        return this._pickRoleText(
            {
                zh: '連線或服務暫時異常，建議確認網路狀態或稍後手動刷新再試。',
                en: 'Service or network hiccup—check connection or manually refresh in a moment.',
            },
            {
                zh: '查詢介面回應異常，請檢查平台參數或稍後手動刷新重試。',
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
                    zh: '已觸發 PvE 毒性暗區過濾，暗區異常權重已歸零排除誤判。',
                    en: 'PvE Toxic DZ filter active—DZ anomaly weight zeroed out to prevent false positives.',
                },
                {
                    zh: '核對確認 PvE 毒性暗區特徵，依據 4 權重已強制歸零排除誤判。',
                    en: 'Toxic DZ PvE profile confirmed; Track 4 weight zeroed to eliminate false-positive risk.',
                }
            );
        }

        // 2. High anomaly + low hours
        if ((isHighRisk || activeTracks.length >= 2) && hours > 0 && hours < 150) {
            return this._pickRoleText(
                {
                    zh: '總時數偏低但關鍵輸出落在極端區間，需留意開掛新號或轉平台小號。',
                    en: 'Low playtime with extreme output—watch for fresh cheat accounts or platform-switch alts.',
                },
                {
                    zh: '時數樣本極淺卻觸發多項異常極值，高機率為免洗新號或轉平台小號。',
                    en: 'Shallow hours paired with multiple anomaly peaks—likely a throwaway or alt account.',
                }
            );
        }

        // 3. Single track elevated + high hours
        if (activeTracks.length === 1 && hours >= 300) {
            return this._pickRoleText(
                {
                    zh: '僅單一指標偏高但帳號時數深厚，常見於特定流派老手，不建議單憑一項定罪。',
                    en: 'Single metric elevated on a veteran account—common for specialized builds; avoid single-stat judgment.',
                },
                {
                    zh: '僅單一軌道偏高、其餘三項正常且時數深厚，屬特定流派特徵，不建議單項定罪。',
                    en: 'One track elevated while others hold steady on high hours—likely build specialization, not conclusive.',
                }
            );
        }

        // 4. Clean but very low hours
        if (riskLevel === 'CLEAN' && hours < 50) {
            return this._pickRoleText(
                {
                    zh: '目前無異常標記，但遊玩時數樣本偏少，參考價值有限。',
                    en: 'No flags yet, though playtime sample is small—treat verdict as preliminary.',
                },
                {
                    zh: '目前無異常證據，惟帳號時數樣本偏少，統計參考價值有限。',
                    en: 'No anomalies detected, but low playtime limits statistical confidence.',
                }
            );
        }

        // 5. General role-flavored insight
        if (isHighRisk) {
            return this._pickRoleText(
                {
                    zh: '多項異常特徵同時成立，建議搭配實戰錄影與隊友紀錄交叉核對。',
                    en: 'Multiple anomaly markers align—cross-check with gameplay footage if available.',
                },
                {
                    zh: '高風險異常證據成立，建議核對完整 ID 與平台後執行舉報。',
                    en: 'High-risk anomaly evidence confirmed—verify ID and platform before reporting.',
                }
            );
        }

        if (riskLevel === 'WATCHLIST' || statusKey === 'WATCH') {
            return this._pickRoleText(
                {
                    zh: '部分指標略高於常態，建議展開明細確認是否為特定流派刷分所致。',
                    en: 'Select metrics sit above norm—expand breakdown to check for specialized farming.',
                },
                {
                    zh: '部分軌道出現邊緣波動，建議列入觀察並持續追蹤後續戰績變化。',
                    en: 'Marginal variance detected on select tracks—keep on watchlist and monitor.',
                }
            );
        }

        return this._pickRoleText(
            {
                zh: '四項指標與行為基準吻合，無單項極端異常，可放心組隊。',
                en: 'All 4 tracks align with baseline—no extreme spikes, safe to squad up.',
            },
            {
                zh: '四軌稽核全數通過，帳號行為與時數分佈一致，未見異常波動。',
                en: 'All 4 audit tracks passed; playtime and output distribution remain consistent.',
            }
        );
    }

    showSearchHelp() {
        this._talk(2600);
        this._setTemporarySpeech(
            this._pickRoleText(
                {
                    zh: '常見原因：① PC/PSN/Xbox 平台未切對 ② Xbox ID 空白須保留 ③ 剛改名或未公開統計同步延遲。',
                    en: 'Check: ① PC/PSN/Xbox platform ② Keep spaces in Xbox IDs ③ Recent rename or private stats sync delay.',
                },
                {
                    zh: '排錯檢查：① 確認 PC/PSN/Xbox 平台 ② Xbox ID 須保留空白 ③ 改名或未公開統計可能有同步延遲。',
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
                    zh: '交叉判讀：看「帳號總時數 × 多項指標同時異常」，不憑單一紅字或功勳數直接定罪。',
                    en: 'Cross-check total playtime × multiple flagged tracks—never convict on a single red stat or Commendation.',
                },
                {
                    zh: '風控原則：須結合「帳號總時數 × 多軌同時異常」，單項紅字或功勳數不足以直接定罪。',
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
                    zh: '暗區擊殺呈現 PvE 刷怪特徵，依據 4 已自動歸零防誤判，可安心視為正常玩家。',
                    en: 'DZ stats match PvE farming; Track 4 was zeroed to prevent false positives—safe to clear.',
                },
                {
                    zh: '毒性暗區過濾器已攔截 PvE 刷怪誤差，四軌無實質外掛證據。',
                    en: 'Toxic DZ filter intercepted PvE farming variance; no cheat evidence across all 4 tracks.',
                }
            );
        } else if (activeTracks.length >= 2) {
            const top1 = i18n ? i18n.localizeTrack(activeTracks[0]).name : activeTracks[0].name;
            const top2 = i18n ? i18n.localizeTrack(activeTracks[1]).name : activeTracks[1].name;
            msg = this._pickRoleText(
                {
                    zh: `同時觸發「${top1}」與「${top2}」，${hours < 150 ? '且帳號時數偏淺，高機率非單純老手流派。' : '多軌交叉成立，建議核對明細後評估舉報。'}`,
                    en: `Both ${top1} & ${top2} triggered—${hours < 150 ? 'paired with shallow hours, unlikely a veteran build.' : 'multi-track overlap warrants closer review.'}`,
                },
                {
                    zh: `雙重異常「${top1}」＋「${top2}」同時成立${hours < 150 ? '且時數樣本極淺，風險訊號明確。' : '，建議展開明細核對後帶入舉報。'}`,
                    en: `Dual flags (${top1} + ${top2}) confirmed${hours < 150 ? ' with shallow hours—strong risk signal.' : '; inspect details and report if verified.'}`,
                }
            );
        } else if (activeTracks.length === 1) {
            const top1 = i18n ? i18n.localizeTrack(activeTracks[0]).name : activeTracks[0].name;
            msg = hours >= 300
                ? this._pickRoleText(
                    {
                        zh: `僅「${top1}」單項偏高但累積時數深厚，常見於火體/爆頭專精老手，建議保守看待。`,
                        en: `Only ${top1} is elevated on a high-hour account—typical of specialized builds; stay cautious.`,
                    },
                    {
                        zh: `單一軌道「${top1}」偏高而其餘三項正常，搭配高時數通常屬流派極端值，不足單項定罪。`,
                        en: `Single track (${top1}) elevated while others stay normal on high hours—not enough to convict alone.`,
                    }
                )
                : this._pickRoleText(
                    {
                        zh: `僅「${top1}」偏高且總時數不算深，建議觀察後續場次或搭配批次對照。`,
                        en: `${top1} is elevated with moderate hours—compare via Batch Scan or monitor future runs.`,
                    },
                    {
                        zh: `「${top1}」單軌觸發且時數樣本有限，建議列入觀察名單並交叉對照隊友數據。`,
                        en: `${top1} triggered with limited hours—keep on watchlist and cross-check squadmates.`,
                    }
                );
        } else {
            msg = hours < 50
                ? this._pickRoleText(
                    {
                        zh: '四項指標雖未超標，但總時數仍低，尚無法完全排除剛起步小號。',
                        en: 'All 4 tracks are clear, though low total hours mean alt-account possibility remains.',
                    },
                    {
                        zh: '四軌均未觸發警戒，惟樣本時數過低，建議累積更多場次後再複核。',
                        en: 'No tracks flagged, but sample hours are too low for high-confidence clearance.',
                    }
                )
                : this._pickRoleText(
                    {
                        zh: '四軌與前置過濾全數通過，輸出效率符合該時數區間的正常老手分佈。',
                        en: 'All 4 tracks and pre-filters passed; output matches normal veteran distribution.',
                    },
                    {
                        zh: '四項核心指標與時數結構完全吻合，無可疑作弊特徵。',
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
                en ? 'Full Discord report copied.' : '已複製完整 Discord 報告。',
                2400
            );
            return;
        }
        this._setTemporarySpeech(
            en ? 'Discord report action unavailable.' : '找不到 Discord 報告複製函式。',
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
