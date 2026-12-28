/**
 * SHD-Audit 公開版管理後台「防外洩浮水印」與「放大版頂部內部審核警語」共用模組
 * 由後端環境變數 ADMIN_WATERMARK_ENABLED（預設 true）與 ADMIN_WATERMARK_SECRET 控制。
 * 不包含任何站點專屬編號、固定鹽值或零寬字元解碼器。
 */
(function (global) {
    'use strict';

    const OVERLAY_ID = 'shd-admin-watermark-overlay';
    const BANNER_ID = 'shd-admin-policy-banner';

    const state = {
        active: false,
        enabled: true,
        watermarkCode: '',
        signatureName: '',
        tileDataUrl: '',
        lastIsLight: null,
        observer: null,
        themeObserver: null,
    };

    function _isEn(langOverride) {
        try {
            if (langOverride) return String(langOverride).toLowerCase().indexOf('en') === 0;
            if (global.SHD_I18N && typeof global.SHD_I18N.getLang === 'function') {
                return String(global.SHD_I18N.getLang() || '').toLowerCase().indexOf('en') === 0;
            }
            if (global.localStorage) {
                const saved = global.localStorage.getItem('shd_lang') || global.localStorage.getItem('lang') || '';
                if (saved) return String(saved).toLowerCase().indexOf('en') === 0;
            }
        } catch (_) {}
        return String(document.documentElement.lang || '').toLowerCase().startsWith('en');
    }

    function _getBannerCopy(langOverride) {
        if (_isEn(langOverride)) {
            return 'INTERNAL AUDIT ONLY | Do not share screenshots or internal review notes | View watermark active';
        }
        return '內部審核專用｜請勿外流截圖與審核摘要｜已開啟防外洩檢視標記';
    }

    function _isLightTheme() {
        try {
            return Boolean(typeof document !== 'undefined' && document.documentElement && document.documentElement.classList && document.documentElement.classList.contains('light'));
        } catch (_) {
            return false;
        }
    }

    (function _injectAdminGuardThemeStyles() {
        if (typeof document === 'undefined' || document.getElementById('shd-admin-guard-theme-css')) return;
        const s = document.createElement('style');
        s.id = 'shd-admin-guard-theme-css';
        s.textContent = [
            '.shd-guard-banner{background:rgba(69,26,3,0.35);border-color:rgba(245,158,11,0.45);color:#FEF3C7;}',
            '.shd-guard-banner .shd-guard-icon{color:#FBBF24;}',
            '.shd-guard-banner .shd-guard-badge{background:rgba(245,158,11,0.15);border-color:rgba(251,191,36,0.35);color:#FDE68A;}',
            'html.light .shd-guard-banner{background:#FEF3C7;border-color:#F59E0B;color:#92400E;}',
            'html.light .shd-guard-banner .shd-guard-icon{color:#B45309;}',
            'html.light .shd-guard-banner .shd-guard-badge{background:#FDE68A;border-color:#D97706;color:#78350F;}',
        ].join('');
        document.head.appendChild(s);
    })();

    function _buildWatermarkTile(code, isLight) {
        if (!code || typeof document === 'undefined') return '';
        const light = (typeof isLight === 'boolean') ? isLight : _isLightTheme();
        const canvas = document.createElement('canvas');
        const width = 320;
        const height = 200;
        canvas.width = width;
        canvas.height = height;
        const ctx = canvas.getContext('2d');
        if (!ctx) return '';

        ctx.clearRect(0, 0, width, height);
        ctx.save();
        ctx.translate(width / 2, height / 2);
        ctx.rotate((-26 * Math.PI) / 180);
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.font = '600 13px "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace';

        if (light) {
            // 亮色模式：淡深灰字（rgba(15, 23, 42, 0.068)），可辨識防外流又不干擾閱讀
            ctx.fillStyle = 'rgba(15, 23, 42, 0.068)';
            ctx.fillText(code, 0, 0);
            ctx.font = '500 11px "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace';
            ctx.fillStyle = 'rgba(15, 23, 42, 0.058)';
            ctx.fillText(code, 0, 73);
        } else {
            // 深色模式：維持原本雙層正負對比低透明度淡白字
            ctx.fillStyle = 'rgba(0, 0, 0, 0.032)';
            ctx.fillText(code, 1, 1);
            ctx.fillStyle = 'rgba(255, 255, 255, 0.032)';
            ctx.fillText(code, 0, 0);
            ctx.font = '500 11px "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace';
            ctx.fillStyle = 'rgba(0, 0, 0, 0.028)';
            ctx.fillText(code, 1, 74);
            ctx.fillStyle = 'rgba(255, 255, 255, 0.028)';
            ctx.fillText(code, 0, 73);
        }
        ctx.restore();

        try {
            return canvas.toDataURL('image/png');
        } catch (_) {
            return '';
        }
    }

    function _ensureWatermarkOverlay() {
        if (!state.active || !state.enabled || !state.watermarkCode || !document.body) return;
        let el = document.getElementById(OVERLAY_ID);
        if (!el) {
            el = document.createElement('div');
            el.id = OVERLAY_ID;
            el.setAttribute('aria-hidden', 'true');
            document.body.appendChild(el);
        }
        const isLight = _isLightTheme();
        if (!state.tileDataUrl || state.lastIsLight !== isLight) {
            state.lastIsLight = isLight;
            state.tileDataUrl = _buildWatermarkTile(state.watermarkCode, isLight);
        }
        el.style.cssText = [
            'position: fixed',
            'inset: 0',
            'width: 100vw',
            'height: 100vh',
            'pointer-events: none',
            'user-select: none',
            '-webkit-user-select: none',
            'z-index: 9998',
            'background-repeat: repeat',
            'background-position: 0 0',
            state.tileDataUrl ? `background-image: url("${state.tileDataUrl}")` : '',
        ].filter(Boolean).join('; ') + ';';
    }

    function _watchWatermarkOverlay() {
        if (state.observer || typeof MutationObserver === 'undefined' || !document.body) return;
        state.observer = new MutationObserver(function () {
            if (!state.active || !state.enabled || !state.watermarkCode) return;
            const el = document.getElementById(OVERLAY_ID);
            if (!el || el.style.display === 'none' || el.style.visibility === 'hidden' || el.style.opacity === '0') {
                _ensureWatermarkOverlay();
            }
        });
        state.observer.observe(document.body, {
            childList: true,
            attributes: true,
            subtree: true,
            attributeFilter: ['style', 'class'],
        });
        if (!state.themeObserver && document.documentElement) {
            state.themeObserver = new MutationObserver(function () {
                if (!state.active || !state.enabled || !state.watermarkCode) return;
                const isLightNow = _isLightTheme();
                if (state.lastIsLight !== isLightNow) {
                    state.lastIsLight = isLightNow;
                    state.tileDataUrl = _buildWatermarkTile(state.watermarkCode, isLightNow);
                    _ensureWatermarkOverlay();
                }
            });
            state.themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
        }
    }

    function _removeWatermarkOverlay() {
        const el = document.getElementById(OVERLAY_ID);
        if (el && el.parentNode) el.parentNode.removeChild(el);
    }

    function _ensureBanner(langOverride) {
        if (!state.active) return;
        const host = document.getElementById('admin-guard-banner-slot') || document.getElementById('admin-dashboard');
        if (!host) return;
        let banner = document.getElementById(BANNER_ID);
        if (!banner) {
            banner = document.createElement('div');
            banner.id = BANNER_ID;
            host.insertBefore(banner, host.firstChild);
        }
        banner.className = 'shd-guard-banner w-full rounded-xl border px-6 py-4 flex flex-wrap items-center justify-between gap-3 text-base';
        const wmBadge = state.enabled && state.watermarkCode
            ? `<span class="shd-guard-badge px-3 py-1 rounded-md border font-mono text-xs sm:text-sm font-bold">${state.watermarkCode}</span>`
            : '';
        banner.innerHTML = `
            <div class="flex items-center gap-3 min-w-0">
                <i class="fa-solid fa-shield-halved shd-guard-icon text-lg flex-shrink-0"></i>
                <span class="font-bold tracking-wide leading-snug">${_getBannerCopy(langOverride)}</span>
            </div>
            ${wmBadge}
        `;
    }

    async function init() {
        try {
            const resp = await fetch('/api/admin/watermark-config', { credentials: 'same-origin' });
            if (!resp.ok) {
                destroy();
                return;
            }
            const cfg = await resp.json();
            state.active = true;
            state.enabled = Boolean(cfg.enabled);
            state.watermarkCode = String(cfg.watermark_code || '');
            state.signatureName = String(cfg.signature_name || '');
            state.tileDataUrl = '';
            state.lastIsLight = null;
            _ensureBanner();
            if (state.enabled && state.watermarkCode) {
                _ensureWatermarkOverlay();
                _watchWatermarkOverlay();
            } else {
                _removeWatermarkOverlay();
            }
        } catch (_) {
            // 靜默忽略未登入或網路中斷
        }
    }

    function refreshLang(ev) {
        const nextLang = (ev && ev.detail && ev.detail.lang) ? ev.detail.lang : '';
        if (state.active) {
            _ensureBanner(nextLang);
        }
    }

    function destroy() {
        state.active = false;
        state.watermarkCode = '';
        state.tileDataUrl = '';
        state.lastIsLight = null;
        if (state.observer) {
            state.observer.disconnect();
            state.observer = null;
        }
        if (state.themeObserver) {
            state.themeObserver.disconnect();
            state.themeObserver = null;
        }
        _removeWatermarkOverlay();
        const banner = document.getElementById(BANNER_ID);
        if (banner && banner.parentNode) banner.parentNode.removeChild(banner);
    }

    global.SHDAdminGuard = {
        init: init,
        refreshLang: refreshLang,
        destroy: destroy,
    };

    document.addEventListener('shd:langchange', refreshLang);
    global.addEventListener('shd:langchange', refreshLang);
})(window);
