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
        observer: null,
    };

    function _isEn() {
        try {
            if (global.SHD_I18N && typeof global.SHD_I18N.getLang === 'function') {
                return global.SHD_I18N.getLang() === 'en';
            }
        } catch (_) {}
        return String(document.documentElement.lang || '').toLowerCase().startsWith('en');
    }

    function _getBannerCopy() {
        if (_isEn()) {
            return 'INTERNAL AUDIT ONLY | Do not share screenshots or internal review notes | View watermark active';
        }
        return '內部審核專用｜請勿外流截圖與審核摘要｜已開啟防外洩檢視標記';
    }

    function _buildWatermarkTile(code) {
        if (!code || typeof document === 'undefined') return '';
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

        ctx.fillStyle = 'rgba(0, 0, 0, 0.032)';
        ctx.fillText(code, 1, 1);
        ctx.fillStyle = 'rgba(255, 255, 255, 0.032)';
        ctx.fillText(code, 0, 0);

        ctx.font = '500 11px "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace';
        ctx.fillStyle = 'rgba(0, 0, 0, 0.028)';
        ctx.fillText(code, 1, 74);
        ctx.fillStyle = 'rgba(255, 255, 255, 0.028)';
        ctx.fillText(code, 0, 73);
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
        if (!state.tileDataUrl) {
            state.tileDataUrl = _buildWatermarkTile(state.watermarkCode);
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
    }

    function _removeWatermarkOverlay() {
        const el = document.getElementById(OVERLAY_ID);
        if (el && el.parentNode) el.parentNode.removeChild(el);
    }

    function _ensureBanner() {
        if (!state.active) return;
        const host = document.getElementById('admin-guard-banner-slot') || document.getElementById('admin-dashboard');
        if (!host) return;
        let banner = document.getElementById(BANNER_ID);
        if (!banner) {
            banner = document.createElement('div');
            banner.id = BANNER_ID;
            host.insertBefore(banner, host.firstChild);
        }
        banner.className = 'w-full rounded-xl border border-amber-500/45 bg-amber-950/35 px-6 py-4 flex flex-wrap items-center justify-between gap-3 text-base text-amber-100';
        const wmBadge = state.enabled && state.watermarkCode
            ? `<span class="px-3 py-1 rounded-md bg-amber-500/15 border border-amber-400/35 font-mono text-xs sm:text-sm font-bold text-amber-200">${state.watermarkCode}</span>`
            : '';
        banner.innerHTML = `
            <div class="flex items-center gap-3 min-w-0">
                <i class="fa-solid fa-shield-halved text-amber-400 text-lg flex-shrink-0"></i>
                <span class="font-bold tracking-wide leading-snug">${_getBannerCopy()}</span>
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

    function refreshLang() {
        if (state.active) {
            _ensureBanner();
        }
    }

    function destroy() {
        state.active = false;
        state.watermarkCode = '';
        state.tileDataUrl = '';
        if (state.observer) {
            state.observer.disconnect();
            state.observer = null;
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
})(window);
