/**
 * SHD-Audit Tactical Guide Canvas Renderer (v3.1)
 * - 1:1 crisp sprite rendering (zero head/face mesh warping)
 * - 18-band localized chest/shoulder breathing (feet/lower body anchored, head stable)
 * - Syllable-synced mouth lip-sync (strictly in 'neutral' state so 'happy' eyes never strobe)
 * - Natural randomized auto-blink
 * - Wrist-anchored rotating SHD / Rogue Watch Hologram
 */
export class SHDGuideRenderer {
  constructor(canvas, config, options = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.config = config;
    this.assetBaseUrl = (options.assetBaseUrl || '').replace(/\/$/, '');
    this.assetVersion = options.assetVersion || '3.4';
    this.agentId = options.agentId || 'female_plain';
    this.expression = 'neutral';
    this.watchMode = 'shd'; // 'shd' | 'scan' | 'rogue'
    this.isTalking = false;
    this.mouthOpen = false;
    this.isBlinking = false;
    this.images = {};
    this._raf = null;
    this._blinkTimer = null;
    this._talkTimer = null;
    this._startTs = performance.now();
    this._ro = new ResizeObserver(() => this.resize());
    this._ro.observe(this.canvas);
    this.resize();
  }

  resize() {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const rect = this.canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    this.canvas.width = Math.round(rect.width * dpr);
    this.canvas.height = Math.round(rect.height * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  async setAgent(agentId) {
    if (!this.config.agents[agentId]) return;
    this.agentId = agentId;
    await this._preloadAgent(agentId);
  }

  async _preloadAgent(agentId) {
    if (this.images[agentId]) return;
    const base = `${this.assetBaseUrl}/${this.config.agents[agentId].basePath}`.replace(/^\/+/, '/');
    const loaded = {};
    await Promise.all(this.config.layers.map(layer => new Promise((resolve) => {
      const img = new Image();
      img.onload = () => { loaded[layer] = img; resolve(); };
      img.onerror = () => resolve();
      img.src = `${base}${layer}.webp?v=${encodeURIComponent(this.assetVersion)}`;
    })));
    this.images[agentId] = loaded;
  }

  setState(expression, watchMode) {
    this.expression = expression || 'neutral';
    if (watchMode) {
      this.watchMode = watchMode;
    } else {
      this.watchMode = (expression === 'rogue' || expression === 'rogue_mask') ? 'rogue' : 'shd';
    }
  }

  setAuditStatus(statusKey) {
    const preset = this.config.auditStateMap[statusKey] || this.config.auditStateMap.IDLE;
    this.setState(preset.expression, preset.watchMode);
    return preset.speech;
  }

  startTalking(durationMs = 2400) {
    this.stopTalking();
    this.isTalking = true;
    const endAt = performance.now() + durationMs;
    const step = () => {
      if (!this.isTalking || performance.now() >= endAt) {
        this.stopTalking();
        return;
      }
      this.mouthOpen = !this.mouthOpen;
      const [lo, hi] = this.config.animation.lipSyncIntervalMs;
      this._talkTimer = setTimeout(step, lo + Math.random() * (hi - lo));
    };
    step();
  }

  stopTalking() {
    this.isTalking = false;
    this.mouthOpen = false;
    if (this._talkTimer) { clearTimeout(this._talkTimer); this._talkTimer = null; }
  }

  async start() {
    await this._preloadAgent(this.agentId);
    this._scheduleBlink();
    const loop = (now) => {
      this._draw((now - this._startTs) / 1000);
      this._raf = requestAnimationFrame(loop);
    };
    this._raf = requestAnimationFrame(loop);
  }

  destroy() {
    if (this._raf) cancelAnimationFrame(this._raf);
    if (this._blinkTimer) clearTimeout(this._blinkTimer);
    this.stopTalking();
    this._ro.disconnect();
  }

  _scheduleBlink() {
    const [lo, hi] = this.config.animation.blinkIntervalMs;
    this._blinkTimer = setTimeout(() => {
      if (this.expression === 'neutral' && !this.isTalking) {
        this.isBlinking = true;
        setTimeout(() => {
          this.isBlinking = false;
          this._scheduleBlink();
        }, this.config.animation.blinkDurationMs);
      } else {
        this._scheduleBlink();
      }
    }, lo + Math.random() * (hi - lo));
  }

  _resolveLayerKey() {
    if (this.isBlinking && this.expression === 'neutral') return 'blink';
    if (this.isTalking && this.mouthOpen && this.expression === 'neutral') return 'talk';
    return this.expression;
  }

  _draw(t) {
    const ctx = this.ctx;
    const rect = this.canvas.getBoundingClientRect();
    const cw = rect.width, ch = rect.height;
    ctx.clearRect(0, 0, cw, ch);

    const bank = this.images[this.agentId];
    if (!bank) return;
    const img = bank[this._resolveLayerKey()] || bank.neutral;
    if (!img) return;

    const framing = this.config.agents[this.agentId].framing || { zoom: 1.0, offsetY: 0.02 };
    const scale = Math.min(cw / img.width, ch / img.height) * 0.98 * framing.zoom;
    const dw = img.width * scale;
    const dh = img.height * scale;
    const dx = (cw - dw) * 0.5;
    const dy = ch * framing.offsetY;

    // 18-band localized chest/shoulder breathing
    const anim = this.config.animation;
    const breath = Math.sin(t * anim.breathSpeed);
    const bands = anim.breathBands;
    const sh = img.height / bands;
    const bdh = dh / bands;

    for (let i = 0; i < bands; i++) {
      const vMid = (i + 0.5) / bands;
      // Smooth bell curve peaking at upper chest/shoulders (v ~ 0.36..0.58), zero at feet (v > 0.85)
      const chestWeight = Math.exp(-Math.pow((vMid - 0.44) / 0.24, 2));
      const liftWeight = Math.max(0, 1 - Math.max(0, (vMid - 0.12) / 0.76));
      const yOff = -breath * anim.breathAmpY * liftWeight;
      const sx = 1 + breath * anim.breathAmpScaleX * chestWeight;
      const bandW = dw * sx;
      const bandX = dx - (bandW - dw) * 0.5;

      ctx.drawImage(
        img,
        0, i * sh, img.width, sh + 0.6,
        bandX, dy + i * bdh + yOff, bandW, bdh + 0.8
      );
    }

    // Wrist-anchored SHD Watch Hologram
    const uv = this.config.agents[this.agentId].watchUV;
    const watchLift = Math.max(0, 1 - Math.max(0, (uv.v - 0.12) / 0.76));
    const wx = dx + dw * uv.u;
    const wy = dy + dh * uv.v - breath * anim.breathAmpY * watchLift;
    this._drawWatchHolo(ctx, wx, wy, dw * 0.055, t);
  }

  _drawWatchHolo(ctx, x, y, r, t) {
    const isRogue = this.watchMode === 'rogue';
    const isScan = this.watchMode === 'scan';
    const color = isRogue ? '239, 68, 68' : (isScan ? '56, 189, 248' : '255, 118, 20');
    const pulse = 0.75 + 0.25 * Math.sin(t * (isRogue ? 5.2 : 2.6));

    ctx.save();
    ctx.translate(x, y);
    ctx.globalCompositeOperation = 'lighter';

    const grad = ctx.createRadialGradient(0, 0, r * 0.1, 0, 0, r * 1.45);
    grad.addColorStop(0, `rgba(${color}, ${0.32 * pulse})`);
    grad.addColorStop(1, `rgba(${color}, 0)`);
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.arc(0, 0, r * 1.45, 0, Math.PI * 2);
    ctx.fill();

    ctx.strokeStyle = `rgba(${color}, ${0.85 * pulse})`;
    ctx.lineWidth = Math.max(1.5, r * 0.08);
    ctx.setLineDash([r * 0.55, r * 0.28]);
    ctx.save();
    ctx.rotate(t * (isScan ? 2.4 : 0.75));
    ctx.beginPath();
    ctx.arc(0, 0, r * 0.92, 0, Math.PI * 2);
    ctx.stroke();
    ctx.restore();

    ctx.setLineDash([r * 0.25, r * 0.2]);
    ctx.lineWidth = Math.max(1, r * 0.05);
    ctx.save();
    ctx.rotate(-t * (isScan ? 3.0 : 1.1));
    ctx.beginPath();
    ctx.arc(0, 0, r * 1.22, 0, Math.PI * 2);
    ctx.stroke();
    ctx.restore();

    ctx.restore();
  }
}
