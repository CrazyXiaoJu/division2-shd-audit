/**
 * SHD-Audit Tactical Guide Live-Illustration Renderer (v4.1)
 * - Natural, artifact-free live-illustration motion (zero floating-mask & zero hand tearing)
 * - Split-layer agents (female_plain, male_plain, male_assault):
 *     zero-slide neck-anchored 3D tilt/nod/micro-yaw + unified upper-body sway + hair breeze
 * - Unified-layer agent (female_assault):
 *     seamless 1:1 sprite with organic upper-body sway so hand-on-headset never detaches
 * - 18-band localized chest/shoulder breathing + natural blink + neutral lip-sync + SHD watch holo
 * - Drop-in compatible with v3.x SHDGuideRenderer API
 */
export class SHDGuideRenderer {
  constructor(canvas, config, options = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.config = config;
    this.assetBaseUrl = (options.assetBaseUrl || '').replace(/\/$/, '');
    this.assetVersion = options.assetVersion || '4.1.2';
    this.agentId = options.agentId || 'female_plain';
    this.expression = 'neutral';
    this.watchMode = 'shd';
    this.isTalking = false;
    this.mouthOpen = false;
    this.isBlinking = false;
    this.enableLiveMotion = options.enableLiveMotion !== false;
    this.trackPointer = options.trackPointer !== false;

    this.images = {};
    this.textures = {};
    this._raf = null;
    this._blinkTimer = null;
    this._talkTimer = null;
    this._startTs = performance.now();
    this._lastTs = this._startTs;

    this.targetX = 0; this.targetY = 0; this.targetZ = 0;
    this.curX = 0; this.curY = 0; this.curZ = 0;
    this.hairX = 0; this.hairVx = 0;

    this.spriteW = config.spriteSize?.width || 720;
    this.spriteH = config.spriteSize?.height || 960;
    this.glCanvas = document.createElement('canvas');
    this.glCanvas.width = this.spriteW;
    this.glCanvas.height = this.spriteH;
    this.gl = this.glCanvas.getContext('webgl', { alpha: true, premultipliedAlpha: true });
    if (this.gl) this._initGL();

    this._onPointerMove = (e) => {
      if (!this.trackPointer || !this.enableLiveMotion) return;
      const rect = this.canvas.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const rig = this._getRig();
      const cx = rect.left + rect.width * rig.pivotUV.u;
      const cy = rect.top + rect.height * rig.faceCenterUV.v;
      const nx = Math.max(-1, Math.min(1, (e.clientX - cx) / (window.innerWidth * 0.45)));
      const ny = Math.max(-1, Math.min(1, (e.clientY - cy) / (window.innerHeight * 0.45)));
      this.targetX = nx;
      this.targetY = ny;
      this.targetZ = nx * 0.65;
    };
    window.addEventListener('pointermove', this._onPointerMove, { passive: true });

    this._ro = new ResizeObserver(() => this.resize());
    this._ro.observe(this.canvas);
    this.resize();
  }

  _getRig() {
    return this.config.agents[this.agentId]?.headRig || {
      mode: 'split',
      pivotUV: { u: 0.5, v: 0.355 },
      faceCenterUV: { u: 0.5, v: 0.245 },
      hairStartV: 0.30,
      hairEndV: 0.43,
      hasLongHair: true,
      maxYawRad: 0.08,
      maxPitchRad: 0.085,
      maxRollRad: 0.075
    };
  }

  setHeadTracking(enabled) { this.trackPointer = !!enabled; }

  setHeadPose(yaw, pitch, roll) {
    this.targetX = Math.max(-1, Math.min(1, yaw || 0));
    this.targetY = Math.max(-1, Math.min(1, pitch || 0));
    this.targetZ = Math.max(-1, Math.min(1, roll || 0));
  }

  resize() {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const rect = this.canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    this.canvas.width = Math.round(rect.width * dpr);
    this.canvas.height = Math.round(rect.height * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  _initGL() {
    const gl = this.gl;
    const vsSrc = `
      attribute vec2 a_uv;
      uniform vec2 u_pivot;
      uniform vec2 u_faceCenter;
      uniform float u_hairStartV;
      uniform float u_hairEndV;
      uniform float u_hasLongHair;
      uniform float u_yawRad;
      uniform float u_pitchRad;
      uniform float u_rollRad;
      uniform float u_hairLag;
      uniform float u_time;
      varying vec2 v_uv;

      void main() {
        vec2 uv = a_uv;
        v_uv = uv;

        // Aspect-corrected 3D coordinates directly centered on neck pivot (zOffset = 0 => zero sideways slide!)
        float px = (uv.x - u_pivot.x) * 0.75;
        float py = -(uv.y - u_pivot.y);

        // Very gentle dome depth only on upper face, zero at pivot so chin stays 100% seated on neck
        float rx = clamp((uv.x - u_faceCenter.x) / 0.22, -1.0, 1.0);
        float ry = clamp((uv.y - u_faceCenter.y) / 0.26, -1.0, 1.0);
        float pz = 0.032 * cos(rx * 1.5708) * cos(ry * 0.9) * smoothstep(u_pivot.y + 0.01, u_pivot.y - 0.06, uv.y);

        // Soft organic breeze & tilt inertia on long hair tails
        if (u_hasLongHair > 0.5) {
          float hairWeight = smoothstep(u_hairStartV, u_hairEndV, uv.y)
                           * smoothstep(0.05, 0.14, abs(uv.x - u_faceCenter.x));
          float breeze = sin(u_time * 1.9 + uv.x * 5.5) * 0.0022;
          px += (u_hairLag * 0.018 + breeze) * hairWeight;
        }

        vec3 pos = vec3(px, py, pz);

        // 1. Gentle Z-axis head tilt (Roll)
        float cz = cos(-u_rollRad), sz = sin(-u_rollRad);
        pos.xy = vec2(pos.x * cz - pos.y * sz, pos.x * sz + pos.y * cz);

        // 2. Gentle X-axis nod (Pitch)
        float cxA = cos(u_pitchRad), sxA = sin(u_pitchRad);
        pos.yz = vec2(pos.y * cxA - pos.z * sxA, pos.y * sxA + pos.z * cxA);

        // 3. Subtle Y-axis perspective turn (Yaw) with pivot locked in place
        float cyA = cos(u_yawRad), syA = sin(u_yawRad);
        pos.xz = vec2(pos.x * cyA + pos.z * syA, -pos.x * syA + pos.z * cyA);

        float camZ = 1.85;
        float persp = camZ / (camZ - pos.z);
        vec2 proj = pos.xy * persp;

        vec2 finalUV = vec2(proj.x / 0.75 + u_pivot.x, u_pivot.y - proj.y);
        vec2 clip = vec2(finalUV.x * 2.0 - 1.0, 1.0 - finalUV.y * 2.0);
        gl_Position = vec4(clip, 0.0, 1.0);
      }
    `;
    const fsSrc = `
      precision mediump float;
      uniform sampler2D u_tex;
      varying vec2 v_uv;
      void main() { gl_FragColor = texture2D(u_tex, v_uv); }
    `;
    const compile = (type, src) => {
      const s = gl.createShader(type);
      gl.shaderSource(s, src);
      gl.compileShader(s);
      return s;
    };
    const prog = gl.createProgram();
    gl.attachShader(prog, compile(gl.VERTEX_SHADER, vsSrc));
    gl.attachShader(prog, compile(gl.FRAGMENT_SHADER, fsSrc));
    gl.linkProgram(prog);
    gl.useProgram(prog);
    this.prog = prog;

    const N = 32;
    const verts = [], indices = [];
    for (let y = 0; y <= N; y++) for (let x = 0; x <= N; x++) verts.push(x / N, y / N);
    for (let y = 0; y < N; y++) {
      for (let x = 0; x < N; x++) {
        const i = y * (N + 1) + x;
        indices.push(i, i + 1, i + N + 1, i + 1, i + N + 2, i + N + 1);
      }
    }
    this.indexCount = indices.length;

    const vbo = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(verts), gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(prog, 'a_uv');
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);

    const ibo = gl.createBuffer();
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, ibo);
    gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, new Uint16Array(indices), gl.STATIC_DRAW);

    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
  }

  _createTexture(img) {
    const gl = this.gl;
    const tex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, img);
    return tex;
  }

  async setAgent(agentId) {
    if (!this.config.agents[agentId]) return;
    this.agentId = agentId;
    await this._preloadAgent(agentId);
  }

  async _preloadAgent(agentId) {
    if (this.images[agentId]) return;
    const base = `${this.assetBaseUrl}/${this.config.agents[agentId].basePath}`.replace(/^\/+/, '/');
    const rig = this.config.agents[agentId].headRig || { mode: 'split' };
    const keys = rig.mode === 'unified'
      ? [...this.config.layers]
      : ['body_base', 'body_mask', ...this.config.layers.map(l => `head_${l}`)];
    const loaded = {};
    const texBank = {};
    await Promise.all(keys.map(key => new Promise((resolve) => {
      const img = new Image();
      img.onload = () => {
        loaded[key] = img;
        if (key.startsWith('head_') && this.gl) texBank[key] = this._createTexture(img);
        resolve();
      };
      img.onerror = () => resolve();
      img.src = `${base}${key}.webp?v=${encodeURIComponent(this.assetVersion)}`;
    })));
    this.images[agentId] = loaded;
    this.textures[agentId] = texBank;
  }

  setState(expression, watchMode) {
    this.expression = expression || 'neutral';
    this.watchMode = watchMode || ((expression === 'rogue' || expression === 'rogue_mask') ? 'rogue' : 'shd');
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
      if (!this.isTalking || performance.now() >= endAt) { this.stopTalking(); return; }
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
    this._lastTs = performance.now();
    this._lastFrameTs = this._lastTs;
    const minFrameMs = 1000 / 30;
    const loop = (now) => {
      if (now - this._lastFrameTs >= minFrameMs) {
        const dt = Math.min(0.05, (now - this._lastTs) / 1000);
        this._lastTs = now;
        this._lastFrameTs = now;
        this._step((now - this._startTs) / 1000, dt);
      }
      this._raf = requestAnimationFrame(loop);
    };
    this._raf = requestAnimationFrame(loop);
  }

  destroy() {
    if (this._raf) cancelAnimationFrame(this._raf);
    if (this._blinkTimer) clearTimeout(this._blinkTimer);
    window.removeEventListener('pointermove', this._onPointerMove);
    this.stopTalking();
    this._ro.disconnect();
  }

  _scheduleBlink() {
    const [lo, hi] = this.config.animation.blinkIntervalMs;
    this._blinkTimer = setTimeout(() => {
      if (this.expression === 'neutral' && !this.isTalking) {
        this.isBlinking = true;
        setTimeout(() => { this.isBlinking = false; this._scheduleBlink(); }, this.config.animation.blinkDurationMs);
      } else {
        this._scheduleBlink();
      }
    }, lo + Math.random() * (hi - lo));
  }

  _resolveExpr() {
    if (this.isBlinking && this.expression === 'neutral') return 'blink';
    if (this.isTalking && this.mouthOpen && this.expression === 'neutral') return 'talk';
    return this.expression;
  }

  _step(t, dt) {
    // Organic breathing-synced idle micro-motion
    const idleX = Math.sin(t * 0.85) * 0.14;
    const idleY = Math.sin(t * 1.15) * 0.12 + (this.isTalking ? Math.sin(t * 6.8) * 0.22 : 0);
    const idleZ = Math.sin(t * 0.72 + 0.6) * 0.18;

    const smooth = 1 - Math.exp(-6.5 * dt);
    const prevZ = this.curZ;
    this.curX += ((this.targetX + idleX) - this.curX) * smooth;
    this.curY += ((this.targetY + idleY) - this.curY) * smooth;
    this.curZ += ((this.targetZ + idleZ) - this.curZ) * smooth;

    const velZ = (this.curZ - prevZ) / Math.max(dt, 0.001);
    const targetLag = -velZ * 0.12 - this.curZ * 0.45;
    const force = (targetLag - this.hairX) * 65 - this.hairVx * 8.5;
    this.hairVx += force * dt;
    this.hairX += this.hairVx * dt;

    this._draw(t, this._getRig());
  }

  _draw(t, rig) {
    const ctx = this.ctx;
    const rect = this.canvas.getBoundingClientRect();
    const cw = rect.width, ch = rect.height;
    ctx.clearRect(0, 0, cw, ch);

    const bank = this.images[this.agentId];
    if (!bank) return;

    const framing = this.config.agents[this.agentId].framing || { zoom: 1.0, offsetY: 0.02 };
    const scale = Math.min(cw / this.spriteW, ch / this.spriteH) * 0.98 * framing.zoom;
    const dw = this.spriteW * scale;
    const dh = this.spriteH * scale;
    const dx = (cw - dw) * 0.5;
    const dy = ch * framing.offsetY;

    const anim = this.config.animation;
    const breath = Math.sin(t * anim.breathSpeed);
    const bands = anim.breathBands;
    const sh = this.spriteH / bands;
    const bdh = dh / bands;
    const expr = this._resolveExpr();

    // Subtle whole-upper-body organic sway so head & torso move as ONE living person!
    const swayAngle = this.enableLiveMotion ? this.curZ * (rig.mode === 'unified' ? 0.022 : 0.012) : 0;
    const pivotX = dx + dw * 0.5;
    const pivotY = dy + dh * 0.78;

    ctx.save();
    ctx.translate(pivotX, pivotY);
    ctx.rotate(swayAngle);
    ctx.translate(-pivotX, -pivotY);

    if (rig.mode === 'unified') {
      // Seamless 1:1 unified sprite (female_assault: hand-on-headset stays 100% locked!)
      const img = bank[expr] || bank.neutral;
      if (img) {
        for (let i = 0; i < bands; i++) {
          const vMid = (i + 0.5) / bands;
          const chestWeight = Math.exp(-Math.pow((vMid - 0.44) / 0.24, 2));
          const liftWeight = Math.max(0, 1 - Math.max(0, (vMid - 0.12) / 0.76));
          const yOff = -breath * anim.breathAmpY * scale * liftWeight;
          const sx = 1 + breath * anim.breathAmpScaleX * chestWeight;
          const bandW = dw * sx;
          const bandX = dx - (bandW - dw) * 0.5;
          ctx.drawImage(img, 0, i * sh, this.spriteW, sh + 0.6, bandX, dy + i * bdh + yOff, bandW, bdh + 0.8);
        }
      }
    } else {
      // Split live-illustration mode (female_plain, male_plain, male_assault)
      const bodyImg = bank[this.expression === 'rogue_mask' ? 'body_mask' : 'body_base'] || bank.body_base;
      const headKey = `head_${expr}`;
      const headImg = bank[headKey] || bank.head_neutral;

      if (bodyImg) {
        for (let i = 0; i < bands; i++) {
          const vMid = (i + 0.5) / bands;
          const chestWeight = Math.exp(-Math.pow((vMid - 0.44) / 0.24, 2));
          const liftWeight = Math.max(0, 1 - Math.max(0, (vMid - 0.12) / 0.76));
          const yOff = -breath * anim.breathAmpY * scale * liftWeight;
          const sx = 1 + breath * anim.breathAmpScaleX * chestWeight;
          const bandW = dw * sx;
          const bandX = dx - (bandW - dw) * 0.5;
          ctx.drawImage(bodyImg, 0, i * sh, this.spriteW, sh + 0.6, bandX, dy + i * bdh + yOff, bandW, bdh + 0.8);
        }
      }

      const headLiftY = -breath * anim.breathAmpY * scale * 0.95;
      const tex = this.textures[this.agentId]?.[headKey];
      if (this.enableLiveMotion && this.gl && tex) {
        const gl = this.gl;
        gl.viewport(0, 0, this.spriteW, this.spriteH);
        gl.clearColor(0, 0, 0, 0);
        gl.clear(gl.COLOR_BUFFER_BIT);
        gl.useProgram(this.prog);
        gl.activeTexture(gl.TEXTURE0);
        gl.bindTexture(gl.TEXTURE_2D, tex);
        gl.uniform2f(gl.getUniformLocation(this.prog, 'u_pivot'), rig.pivotUV.u, rig.pivotUV.v);
        gl.uniform2f(gl.getUniformLocation(this.prog, 'u_faceCenter'), rig.faceCenterUV.u, rig.faceCenterUV.v);
        gl.uniform1f(gl.getUniformLocation(this.prog, 'u_hairStartV'), rig.hairStartV ?? 0.30);
        gl.uniform1f(gl.getUniformLocation(this.prog, 'u_hairEndV'), rig.hairEndV ?? 0.43);
        gl.uniform1f(gl.getUniformLocation(this.prog, 'u_hasLongHair'), rig.hasLongHair ? 1.0 : 0.0);
        gl.uniform1f(gl.getUniformLocation(this.prog, 'u_yawRad'), this.curX * (rig.maxYawRad ?? 0.08));
        gl.uniform1f(gl.getUniformLocation(this.prog, 'u_pitchRad'), this.curY * (rig.maxPitchRad ?? 0.085));
        gl.uniform1f(gl.getUniformLocation(this.prog, 'u_rollRad'), this.curZ * (rig.maxRollRad ?? 0.075));
        gl.uniform1f(gl.getUniformLocation(this.prog, 'u_hairLag'), this.hairX);
        gl.uniform1f(gl.getUniformLocation(this.prog, 'u_time'), t);
        gl.drawElements(gl.TRIANGLES, this.indexCount, gl.UNSIGNED_SHORT, 0);
        ctx.drawImage(this.glCanvas, dx, dy + headLiftY, dw, dh);
      } else if (headImg) {
        ctx.drawImage(headImg, dx, dy + headLiftY, dw, dh);
      }
    }

    // Wrist-anchored SHD Watch Hologram (moves organically with body sway!)
    const uv = this.config.agents[this.agentId].watchUV;
    const watchLift = Math.max(0, 1 - Math.max(0, (uv.v - 0.12) / 0.76));
    const wx = dx + dw * uv.u;
    const wy = dy + dh * uv.v - breath * anim.breathAmpY * scale * watchLift;
    this._drawWatchHolo(ctx, wx, wy, dw * 0.055, t);
    ctx.restore();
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
    ctx.beginPath(); ctx.arc(0, 0, r * 1.45, 0, Math.PI * 2); ctx.fill();
    ctx.strokeStyle = `rgba(${color}, ${0.85 * pulse})`;
    ctx.lineWidth = Math.max(1.5, r * 0.08);
    ctx.setLineDash([r * 0.55, r * 0.28]);
    ctx.save(); ctx.rotate(t * (isScan ? 2.4 : 0.75));
    ctx.beginPath(); ctx.arc(0, 0, r * 0.92, 0, Math.PI * 2); ctx.stroke(); ctx.restore();
    ctx.setLineDash([r * 0.25, r * 0.2]);
    ctx.lineWidth = Math.max(1, r * 0.05);
    ctx.save(); ctx.rotate(-t * (isScan ? 3.0 : 1.1));
    ctx.beginPath(); ctx.arc(0, 0, r * 1.22, 0, Math.PI * 2); ctx.stroke(); ctx.restore();
    ctx.restore();
  }
}
