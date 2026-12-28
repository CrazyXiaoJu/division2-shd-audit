🌐 [繁體中文](README.md) | **English**

# SHD-Audit

> Open-Source Cross-Platform (PC / PSN / Xbox) Agent Stats Audit & Anomaly Analysis Tool for *Tom Clancy's The Division 2*

[![CI](https://github.com/CrazyXiaoJu/division2-shd-audit/actions/workflows/ci.yml/badge.svg)](https://github.com/CrazyXiaoJu/division2-shd-audit/actions/workflows/ci.yml)
[![Release](https://img.shields.io/badge/Version-v2.4.0-FF6B00)](https://github.com/CrazyXiaoJu/division2-shd-audit/releases/tag/v2.4.0)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.110%2B-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Live Demo](https://img.shields.io/badge/Live%20Demo-shd--audit1.com-FF6B00)](https://shd-audit1.com/?lang=en)
[![Bilingual UI](https://img.shields.io/badge/UI-English%20%7C%20%E7%B9%81%E9%AB%94%E4%B8%AD%E6%96%87-0EA5E9)](https://shd-audit1.com/?lang=en)

**SHD-Audit** is a lightweight, self-hostable **Python + FastAPI + SQLite (WAL mode)** web application for querying public *The Division 2* player statistics and surfacing transparent anomaly indicators. **Out of the box, it runs on a single machine with a single Ubisoft credential** and operates reliably on any personal PC or entry-level **1GB RAM Linux VPS**. All risk thresholds and anti-false-positive rules are defined openly in [`config/weights.yaml`](config/weights.yaml) so players and community moderators can review objective evidence instead of relying on opaque scores.

- **Live Demo (English)**: [https://shd-audit1.com/?lang=en](https://shd-audit1.com/?lang=en) (no login required; switchable between English and Traditional Chinese anytime)
- **Discord Bot & Automation API Docs**: [`docs/BOT_API.md`](docs/BOT_API.md)
- **Optional `/recruit` Volunteer Template Setup**: [`docs/recruit_setup.md`](docs/recruit_setup.md) (disabled by default via `RECRUIT_ENABLED=false`)

---

## UI Preview

### Single Agent Audit, 4-Track Scoring & Population PR Benchmarks (Dark Mode)
![SHD-Audit English UI](docs/screenshots/home-en.png)

### One-Click PNG Report Export
![English PNG Report](docs/screenshots/report-card-en.png)

### A.N.N.A. Rogue Terminal Theme & Anonymized Channel Health Popover
![A.N.N.A. Rogue Terminal Theme (English)](docs/screenshots/anna-mode-en.png)
<sub>Note: Demo screenshots are captured from the public demo instance (scaled with optional multi-channel pooling for public traffic); standard self-hosted setups run out of the box with a single credential.</sub>

### Tactical Guide Assistant (Optional, Disabled by Default)

SHD-Audit includes an optional bottom-left interactive Tactical Guide widget on desktop viewports (`>= 1024px`), featuring **Kestrel** and **Warden** dual-agent switching, **Assault / Plainclothes** outfit toggles, **S / M / L / XL** 4-step scaling, and context-aware tactical lines with quick actions (report explanation, one-click Discord Markdown copy, etc.).

> **Disabled by default**: Open-source self-hosted deployments keep the interface clean (`ENABLE_TACTICAL_GUIDE=false`). To enable it, add the following to your `.env` and restart the service:
> ```dotenv
> ENABLE_TACTICAL_GUIDE=true
> ```

| Kestrel (Assault Outfit & Idle Card) | Kestrel (Plainclothes & S/M/L/XL Scaling) |
| :---: | :---: |
| ![Kestrel Assault Outfit](docs/screenshots/guide-kestrel-tactical.png) | ![Kestrel Plainclothes & Scaling](docs/screenshots/guide-kestrel-casual.png) |
| Kestrel in assault tactical gear with the idle guide panel. | Instant outfit switch and S / M / L / XL size control. |

| Warden Agent Switch | Contextual Audit Lines & Quick Actions |
| :---: | :---: |
| ![Warden Agent Switch](docs/screenshots/guide-warden.png) | ![Contextual Audit Actions](docs/screenshots/guide-audit-action.png) |
| One-click switch to Warden with terminal standby lines. | Dynamic risk-based dialogue and quick actions such as copying Discord reports. |

---

## Modular Architecture Overview

### 1. Core Out-of-the-Box Features
Runs out of the box with a single Ubisoft credential—no Discord OAuth2 setup required:
- Cross-platform single-agent audit (`/`), Batch Scan (`/batch`), and 1v1 side-by-side comparison.
- 4-track transparent risk scoring, population PR benchmarks, and 18 playstyle titles.
- Client-side PNG report modal, `1200×630` social share cards, **Full Light / Dark dual theme** (including semantic CSS variables in [`web/static/admin_theme.css`](web/static/admin_theme.css), cutting `html.light !important` overrides by 66%), **zh-TW / en `1,211` bilingual key parity & live hot-switching** (fixing raw `nav.*` keys on `/recruit`, form step numbering `①→②→③`, and duplicate `Data: ProtoTrack.gg` footer text), and daily targeted loot sidebar (`Data: ProtoTrack.gg`)
- RBAC admin console (`/admin/reports`) featuring **light-mode adaptive anti-leak watermarks** (`web/static/admin_guard.js`) and **Custom Title badge & ID color live previews**.

### 2. Optional Module: YAML-Driven `/recruit` Volunteer Template (Off by Default)
- **Disabled by Default**: `RECRUIT_ENABLED=false` returns `404` for `/recruit` and keeps it hidden from the public navigation bar.
- **Fully Configurable**: Copy [`config/recruit.example.yaml`](config/recruit.example.yaml) to `config/recruit.yaml` (gitignored) to customize eligibility, role quotas, dynamic survey questions, and FAQ; see [`docs/recruit_setup.md`](docs/recruit_setup.md).

### 3. Optional Module: Discord Login & Agent Profile Claiming (Off by Default)
- **Open Login or Guild Allowlist**: Leave `DISCORD_ALLOWED_GUILD_IDS` empty to allow **any Discord OAuth2 user** to sign in and claim a profile (requests only the minimal `identify` scope, no `guilds.members.read`), or set comma-separated guild IDs to restrict access.
- **Random Verify Channel Dispatch**: Leave `UBI_VERIFY_CHANNEL_INDEX` empty to randomly dispatch a verification account from the healthy channel pool per 10-minute challenge, or pin/dedicate a specific channel.
- **Inline Profile Customization Panel**: Claimed agents can configure name/badge effects (including preset gradient and holographic templates) and up to 3 custom titles directly on their stats page, and selectively hide individual system playstyle tags—while **anomalous ratings force public reveal of system tags** and sync with the **A.N.N.A.** theme.
- **Admin V2.0 Overview**: `/admin/reports` includes a read-only **V2.0 Binding Overview** tab (`reviewer`+) alongside permanent admin custom titles (which take precedence over user self-customization).

![V2.0 Inline Profile Customization Panel](docs/screenshots/v2-customization-panel.png)

---

## Key Features

### Stats Lookup & Transparent Analysis
- **Cross-Platform Auto-Detection (PC / PSN / Xbox)**: Both Single Audit (`/`) and Batch Scan (`/batch`) auto-detect platforms (checking the 4-hour cache first, skipping empty profiles, and masking PII if no platform has play history). Batch Scan also supports noise cleaning, deduplication, failed-target retry, CSV export, and a **1v1 Side-by-Side Compare Modal**.
- **4-Track Public Scoring Rules (`/weights`) & Key Metric `?` Tooltips**: Computes risk scores from [`config/weights.yaml`](config/weights.yaml) (capped at `min(100.0, total)`: Headshot Performance 45, XP Rate 20, Kill Efficiency 30, True PvP Anomaly 10), paired with `/methodology` statistical appendix, `/api/baseline/summary`, and objective `?` tooltips next to key stats:
  - **4-Tier Thresholds & Labels**: `CLEAN` (`< 25`), `WATCHLIST` (`25–44.9`), `SUSPICIOUS` (`45–64.9`), `HIGH_RISK` (`>= 65`), plus **Verified Whitelist** (`WHITELIST_OVERRIDE`, overrides score to `0.0` while preserving `raw_score`).
  - **Track 1 Headshot Ladder (`headshots_per_hour`)**: `< 600: 0`, `600–699: 10`, `700–999: 20`, `1,000–1,299: 35`, `>= 1,300: 45`.
  - **4 `HIGH_RISK (85.0)` Hard Overrides**: `>= 1,600 HS/h` single-track redline, `>= 1,000 HS/h` with (`HS% >= 30%` or `BS/HS < 2.0`), `>= 1,300 HS/h` with `T2+T3+T4 >= 8`, and `EXTREME_XP_ANOMALY`.
  - **Anti-False-Positive & Special Flags**: Built-in `SKILL_HIT_INFLATION` (skill/oxidizer hit inflation; exempts Rule 3 only, never Rule 1), `AFK_KILL_FARM`, `WHITELIST_OVERRIDE`, plus **Toxic DZ PvE Filter** and **Headshot Kill Integrity Flag**.
- **Population PR Benchmarks & 18 Playstyle Titles**: Calculates percentile ranks (PR) against the cached agent population and awards 18 playstyle, faction, and veteran titles (click any title to view its full trigger rules).
- **Admin-Granted Permanent Custom Titles & ID Color Live Preview (Classic / Solid / Gradient / Holographic)**: Admins can award and inline-edit (`PATCH`) permanent `profile_id`-bound custom titles—including preset styles (Classic) and **custom Solid, 2-Color Gradient, and 3-Color Holographic badges & ID effects** with **live Dark/Light preview** in the admin panel—persisted independently and synced across the web UI, PNG report, and social share card.
- **Historical Snapshot Deltas, Recent Activity Watch & Background Poller**: Records `player_snapshots` with smart deduplication and `monitored_targets` to track recent activity deltas and efficiency trends; includes an optional low-priority `bg_poller` scheduler and randomized whitelist spotcheck framework (all intervals, jitter, backoff, and spotcheck windows are env-configurable and disabled by default). Public queries and `/api/bot/` strictly filter to `passive_24h` and `manual` snapshots.

### Visuals, Report Export & Interactive UX
- **Full Light / Dark Dual Theme & `admin_theme.css` Semantic Variables**: Complete Dark / Light mode across both public pages and the admin console; admin styles are extracted into [`web/static/admin_theme.css`](web/static/admin_theme.css) with semantic `:root` / `html.light` variables (cutting light-mode `!important` overrides by 66%), improving contrast across Triage Notes, summary previews, expandable drawers, and title pills. Also includes SHD Ring / ISAC Bar loading animations and the **A.N.N.A. Rogue Terminal** theme (charcoal black + tactical crimson, keeping `CLEAN` ratings emerald green and supported in PNG exports).
- **Anti-Leak Watermark Auto-Contrast**: [`web/static/admin_guard.js`](web/static/admin_guard.js) (enabled by default via `ADMIN_WATERMARK_ENABLED=true`) watches theme toggles and automatically adjusts diagonal watermark ink density and notice banner styling for light backgrounds.
- **zh-TW / en `1,211` Bilingual Key Parity & Live Hot-Switching**: Defaults to `zh-TW` with instant navbar `繁中 | EN` hot-switching and shareable `?lang=en` URLs across `/`, `/batch`, `/report`, `/weights`, `/methodology`, `/changelog`, `/recruit`, and `/admin/reports`, backed by `nav.*` translation fallbacks and clean single-footer layout (duplicate `Data: ProtoTrack.gg` removed).
- **Daily & Weekly Targeted Loot & Guide Widget (`Data: ProtoTrack.gg`)**: Sticky right sidebar on `>= 1440px` screens (collapsible on `< 1440px`), locally caching ProtoTrack.gg data and icons aligned to the `16:00 UTC+8` daily reset while highlighting curated **★ META** gear from `data/meta_loot.json`; `Data: ProtoTrack.gg` attribution applies strictly to Daily/Weekly Targeted Loot and the optional Guide Widget.
- **Bilingual PNG Report Preview Modal, Discord Summary Copy & `1200×630` Social Share Card**: Client-side Canvas renders a high-resolution PNG report preview (clipboard copy/download) and bilingual Discord Markdown summary; backend Pillow (`/api/card/{platform}/{player}.png`) generates `1200×630` Open Graph cards with real avatar compositing and dynamic anomaly slot replacement.
- **URL Deep Links, Short UUID Copy & Keyboard Shortcuts**: Syncs `?u=<ID>&p=<platform>` after lookup and lets users copy the full `profile_id` from the short UUID pill (`#xxxxxxxx`); includes local recent search history, pinned favorites, `/` to focus, and `Esc` to close modals.

### Reliability, Optional Scaling & Security
- **4-Hour Cache, Single-Flight & Anti-Abuse Throttling**: Shared **4-hour (240-minute)** cache between web UI and `/api/bot/` with a cooldown-protected Force Refresh button, Single-Flight coalescing, upstream throttling & concurrency protection, per-IP rate limiting, 429/403 circuit breakers, and daily cache pruning (`PRAGMA optimize`).
- **Out-of-the-Box Single Channel + Optional Multi-Account Pool**: **A single Ubisoft credential works out of the box.** High-traffic sites can optionally configure a primary proxy (`UBI_PROXY_URL`) and additional account/proxy pool entries for round-robin balancing, failover, TOTP 2FA auto re-login, proactive ticket rotation, Discord Webhook alerts, and weekly health reports.
- **Local Auth (`/auth`), Discord Login Binding & Configurable `/recruit` Template**: Local mode includes `/auth` one-click browser login (`DEPLOY_MODE=cloud` automatically hides visitor entry points and restricts `/auth` to `owner`); optionally enable Discord OAuth2 login & profile claiming, plus the YAML-driven `/recruit` volunteer template (off by default via `RECRUIT_ENABLED=false`, returning `404`; see [`docs/recruit_setup.md`](docs/recruit_setup.md)).
- **Community Reports, RBAC Admin Console & System Health**: Supports public submissions and whitelist appeals (`/report`, with Discord login + bound Ubisoft profile verification for appeals); `/admin/reports` enforces 4-tier RBAC (`owner`, `senior_admin`, `reviewer`, `triage_viewer`) across reports & verified lists, multi-note review timelines, V2.0 Binding Overview, custom title management, immutable audit logs, and system health/usage stats. Public `/health` returns minimal status only, gating detailed telemetry behind admin auth or `INTERNAL_ADMIN_TOKEN`.
- **External Discord Bot & Automation API**: Exposes `GET /api/bot/player/{username}` and `POST /api/bot/reports` for Discord bots or workflows, secured with isolated `X-Bot-Api-Key` auth and tiered rate limits; preserves **100% backward compatibility** for all existing keys and rating enums while adding `timeline_summary` filtered to `passive_24h`/`manual` snapshots (see [`docs/BOT_API.md`](docs/BOT_API.md)).

---

## Quick Start

Requirements: **Python 3.11+**

```bash
# 1. Clone the repository and create a virtual environment
git clone https://github.com/CrazyXiaoJu/division2-shd-audit.git
cd division2-shd-audit
python -m venv .venv

# 2. Activate the virtual environment
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

# 3. Install dependencies (use requirements-cloud.txt for headless cloud VPS)
pip install -r requirements.txt

# 4. Create config file (set MOCK_MODE=true to try the UI offline with mock data)
cp .env.example .env

# 5. Start the web server (listens on http://127.0.0.1:8000 by default)
uvicorn web.app:app --host 127.0.0.1 --port 8000

# 6. Run unit tests
python -m pytest tests/ -q
```

### Directory Structure

```text
division2-shd-audit/
├── config/
│   ├── public_changelog.json     # In-app /changelog public release history data
│   ├── recruit.example.yaml      # Optional: generic /recruit volunteer signup template (off by default)
│   └── weights.yaml              # 4-track scoring rules & filter thresholds (hot-reloadable)
├── data/
│   └── meta_loot.json            # Daily targeted loot ★ META highlights & role tips
├── deploy/
│   ├── Caddyfile.example         # Caddy reverse proxy & automatic HTTPS template
│   ├── backup_db.sh              # SQLite WAL hot-backup & PRAGMA optimize script
│   ├── enable_caddy_https.sh     # Caddy installation helper script
│   ├── oracle_setup.sh           # Ubuntu VPS bootstrap deployment script
│   ├── r2_backup.sh              # Daily AES-256-CBC encrypted Cloudflare R2 hot-backup script
│   ├── r2_restore.sh             # One-click R2 backup download, decrypt & integrity-verified restore script
│   ├── shd-audit-backup.service  # systemd service unit for daily R2 backup
│   ├── shd-audit-backup.timer    # systemd daily timer (03:30 UTC+8)
│   ├── R2_BACKUP.md              # Cloudflare R2 backup & restore manual (zh-TW)
│   └── shd-audit.service         # systemd unit file (binds 127.0.0.1:8000 only)
├── docs/
│   ├── screenshots/              # README UI preview screenshots (EN & zh-TW)
│   ├── BOT_API.md                # External Discord Bot REST API specification
│   └── recruit_setup.md          # Optional: /recruit volunteer template setup guide
├── scripts/
│   └── auto_sync_cloud.py        # Optional: push local session credentials to cloud
├── src/
│   ├── analyzer/                 # Rule evaluation & composite risk analysis engine
│   ├── bot/                      # Optional: built-in Discord Bot example module
│   ├── core/                     # Scorer, population PR, 18 titles, 1200×630 card renderer, targeted loot, client, alerts
│   ├── providers/                # Ubisoft API provider & offline mock provider
│   ├── storage/                  # SQLite WAL cache, snapshots, reports, custom titles, RBAC & logs
│   ├── cli.py                    # CLI lookup utility
│   ├── config.py                 # Environment variable loader
│   └── models.py                 # Pydantic data models
├── web/
│   ├── app.py                    # FastAPI entrypoint, security headers, 2-layer renewal & weekly/prune schedulers
│   ├── routes.py                 # Web routes, REST API, Bot API, share card PNG & anonymous /health
│   ├── static/                   # i18n.js, admin_theme.css, admin_guard.js, fonts, card template, og-banner.png, loot icons & favicon
│   └── templates/                # Jinja2 tactical HUD frontend templates
├── tests/                        # pytest unit test suite
├── .env.example                  # Environment variable template (contains zero real secrets)
├── Dockerfile                    # Container build definition
├── requirements.txt              # Full local dependencies
└── requirements-cloud.txt        # Lightweight cloud dependencies (excludes Playwright)
```

### Core Environment Variables

| Variable | Default | Description |
| :--- | :--- | :--- |
| `DEPLOY_MODE` | `local` | Runtime mode: `local` (self-hosted with `/auth`) or `cloud` (public VPS mode) |
| `MOCK_MODE` | `false` | Set to `true` to preview the UI offline with mock data without Ubisoft login |
| `PUBLIC_BASE_URL` | `http://localhost:8000` | Public base URL used for Open Graph cards, Discord links, and alerts |
| `ADMIN_SYNC_KEY` | *(empty)* | `owner` master key protecting admin panel, key management, weights reload, and `/auth` |
| `BOT_API_KEYS` | *(empty)* | Optional: external Discord Bot keys (`name:secret_key`, comma-separated) |
| `OWNER_ALERT_WEBHOOK_URL` | *(empty)* | Optional: private Discord Webhook URL for owner alerts (silently skipped if unset) |
| `CACHE_TTL_HOURS` | `4` | Automatic stats cache TTL in hours (default: 4h = 240 minutes) |
| `FORCE_REFRESH_COOLDOWN_SECONDS` | `180` | Per-agent manual Force Refresh cooldown in seconds (default: 3 minutes) |
| `UBI_OUTBOUND_MIN_INTERVAL_SECONDS` | `3.0` | Global minimum interval between outbound Ubisoft API requests (seconds) |
| `IP_RATE_LIMIT_PER_MINUTE` | `10` | Per-IP live lookup limit per minute (cache hits are unlimited) |
| `UBI_PROXY_URL` / multi-account pool vars | *(empty)* / `false` | Optional scaling: primary proxy & extra account/proxy pool (not required for single-node; see `.env.example`) |
| `DISCORD_CLIENT_ID` / `DISCORD_CLIENT_SECRET` / `DISCORD_REDIRECT_URI` | *(empty)* | Optional: Discord OAuth2 login settings (`https://your-domain.example/auth/discord/callback`) |
| `DISCORD_ALLOWED_GUILD_IDS` | *(empty)* | Optional: Leave empty to allow all Discord users (`identify` scope only), or set comma-separated guild IDs |
| `SESSION_SECRET` | *(empty)* | Optional: `HttpOnly` session cookie HMAC secret (recommended 32-byte hex) |
| `UBI_VERIFY_CHANNEL_INDEX` / `UBI_VERIFY_DEDICATE_CHANNEL` | *(empty)* / `false` | Optional: Randomly dispatches from healthy channels when empty, or pins/dedicates a specific channel |
| `CLAIM_MAX_PROFILES_PER_USER` | `1` | Optional: Maximum Ubisoft profiles a single Discord account can claim |
| `ENABLE_TACTICAL_GUIDE` | `false` | Optional: enable the desktop bottom-left Tactical Guide widget (Kestrel / Warden); disabled by default |
| `ADMIN_WATERMARK_ENABLED` | `true` | Optional: enable admin console anti-leak watermark & banner (auto-adapts to light mode) |
| `RECRUIT_ENABLED` / `RECRUIT_CONFIG_PATH` | `false` / `config/recruit.example.yaml` | Optional: enable configurable `/recruit` volunteer signup template and YAML path (see [`docs/recruit_setup.md`](docs/recruit_setup.md)) |
| `BG_POLLER_ENABLED` | `false` | Optional: enable low-priority background poller & whitelist spotcheck scheduler (all intervals, jitter & backoff configurable in `.env.example`) |
| `INTERNAL_ADMIN_TOKEN` | *(empty)* | Optional: loopback-only CLI admin token (`127.0.0.1`/`::1` without proxy headers; disabled when empty) |

---

## Advanced Guides & Deployment (Expand to View)

<details>
<summary><strong>🤖 For Non-Developers: Setup with an AI Coding Assistant</strong></summary>

If you are unfamiliar with terminal commands, Python virtual environments, or server configuration, you can download or clone this repository and let an AI coding assistant (**Antigravity, Cursor, Claude Code, Gemini CLI**, etc.) guide you step by step based on your OS.

Copy and paste this prompt into your AI assistant:

```text
I want to run or deploy this SHD-Audit project in my environment, and I don't have much coding or CLI experience.
Please read README.en.md and .env.example first, then ask me the following questions in order and walk me through each step:
1. My OS (Windows / macOS / Linux) and whether I want "local personal lookup only" or "24/7 VPS deployment for my clan/community".
2. Check if Python 3.11+ is installed, create a virtual environment, and install the dependencies.
3. Create .env from .env.example and guide me through the required values (such as ADMIN_SYNC_KEY, PUBLIC_BASE_URL, or MOCK_MODE=true for offline testing).
4. Start the server, verify the homepage and /health in a browser, and help me fix any errors that appear.
```

</details>

<details>
<summary><strong>🚀 Deployment Options (Local Trial / Single-Node VPS / Optional Multi-Channel & Bot API)</strong></summary>

### 1. Local Trial & Weight Tuning (Windows / macOS / Linux)
- No VPS or domain needed—only Python 3.11+ and a virtual environment to run the full web UI at `http://127.0.0.1:8000`.
- Under `DEPLOY_MODE=local`, use `/auth` (or `python login_browser.py`) once to log into Ubisoft Connect; credentials are saved locally in `data/local_session.json`.
- To explore the UI or tune `config/weights.yaml` offline, set `MOCK_MODE=true` in `.env`.

### 2. Entry-Level Single-Node VPS 24/7 Deployment (Clan / Community Self-Hosting)
- Optimized for low-memory environments: **a single credential runs reliably on any 1GB RAM Linux VPS** (Ubuntu, Debian, etc.).
- **Recommended Stack**: `systemd` running `uvicorn` (`--host 127.0.0.1 --port 8000 --workers 1 --limit-concurrency 30`) + SQLite WAL (with per-connection `busy_timeout=5000` lock protection) + reverse proxy (e.g., **Caddy** for automatic HTTPS; templates provided in `deploy/`). When placed behind Cloudflare, the rate limiter automatically reads `CF-Connecting-IP`.
- **Scheduled Backups**: Pair `cron` with `deploy/backup_db.sh` for daily SQLite WAL online hot-backups and `PRAGMA optimize;`.
- **Ubisoft `rm_v1` Operational Notes**:
  1. **Geo-Lock Consistency**: `rememberMeTicket` (`rm_v1`) is bound to the country/region where it was issued. Ensure your initial browser login egress matches your VPS region; afterward, the 25-minute background scheduler handles rolling renewal automatically.
  2. **Single-Instance Rotation Rule**: `rm_v1` is single-use rolling (issuing a new ticket immediately invalidates the previous one). **Never share the same Ubisoft account ticket across multiple running instances**, or they will invalidate each other.

### 3. Optional Scaling: Multi-Account Proxy Pool & External Bot / Automation Integration
- **Multi-Channel Pool (Optional)**: Standard clan or personal deployments only need one credential. For high-concurrency public sites, optional primary proxy (`UBI_PROXY_URL`) and additional account/SOCKS5 proxy pool settings in `.env.example` (with optional TOTP 2FA auto re-login) provide round-robin balancing and instant failover, while keeping public `/health` limited to minimal health status and gating detailed node telemetry behind admin auth.
- **External Discord Bot / Automation Workflows**: Beyond the included `src/bot/discord_bot.py` example, you can integrate external Discord bots or automation tools (webhooks, n8n, etc.) via `GET /api/bot/player/{username}` and `POST /api/bot/reports` with isolated `X-Bot-Api-Key` permissions. See [`docs/BOT_API.md`](docs/BOT_API.md) for full specs.

</details>

<details>
<summary><strong>🔑 How to Obtain a Ubisoft <code>rememberMeTicket</code> (Alt Account Tip + F12 Script)</strong></summary>

### Important Prerequisites
1. **Use a Free Dedicated Alt Account**: Querying public player stats **does NOT require owning *The Division 2***. Register a free dedicated Ubisoft account instead of using your main gaming account.
2. **Geo-Lock Consistency**: Ubisoft binds `rememberMeTicket` (`rm_v1`) to the login IP's country/region. If deploying to a remote VPS in another region, tunnel your browser once through that VPS (e.g., via temporary SSH SOCKS5 tunnel) when obtaining the ticket.
3. **Close the Tab Directly—NEVER Click Sign Out**: Clicking "Sign Out" on Ubisoft's website immediately revokes the newly issued ticket.

### Method 1: Local One-Click Browser Login (Easiest for `DEPLOY_MODE=local`)
1. Install full dependencies and Chromium:
   ```bash
   pip install -r requirements.txt
   playwright install chromium
   ```
2. Run `python login_browser.py` (or open `http://127.0.0.1:8000/auth`), check **"Remember me"**, and sign in.
3. The script intercepts and saves the session to `data/local_session.json`. **Once saved, simply close the window.**

### Method 2: Pure Browser F12 Capture (No Playwright Needed; Ideal for VPS `.env`)
1. Open an Incognito/Private window to `https://connect.ubisoft.com/`—**do not click Sign In yet**.
2. Press **`F12`** → **Console** tab, and paste the following helper snippet (intercepts `rememberMeTicket` locally in memory without sending anything externally):
   ```javascript
   (() => {
     const origFetch = window.fetch;
     window.fetch = async (...args) => {
       const res = await origFetch(...args);
       try {
         const url = typeof args[0] === 'string' ? args[0] : (args[0] && args[0].url) || '';
         if (url.includes('/v3/profiles/sessions')) {
           const clone = res.clone();
           const data = await clone.json();
           if (data && data.rememberMeTicket) {
             console.log('%c[SHD-Audit] Captured rememberMeTicket (copy the full string below):', 'color:#FF6B00;font-weight:bold');
             console.log(data.rememberMeTicket);
           }
         }
       } catch (_) {}
       return res;
     };
     console.log('[SHD-Audit] Interceptor ready. Check "Remember me" and sign in.');
   })();
   ```
3. Return to the login form, check **"Remember me"**, and sign in. The Console will print a 3-segment JWE string starting with `ewogIC...` (or check the **Network** tab → `POST /v3/profiles/sessions` response JSON → `rememberMeTicket`).
4. Paste the exact string into `.env` under `UBI_REMEMBER_ME_TICKET=` (no extra spaces or newlines), **then close the Incognito window directly without signing out**.

</details>

<details>
<summary><strong>🛡️ Admin Panel <code>/admin/reports</code> Keys & Multi-Tier RBAC Login</strong></summary>

### 1. Set the Owner Master Key (`owner`)
Generate a high-entropy random string for `ADMIN_SYNC_KEY` in `.env`:
```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```
- `ADMIN_SYNC_KEY` grants **`owner`** privileges, protecting `/admin/reports`, team API key issuance, custom title management, `/weights` hot-reload, and `/auth` in `DEPLOY_MODE=cloud`.
- Use `OWNER_DISPLAY_NAME` to customize the owner's public verification signature.

### 2. Log In & Issue Team Review Keys (RBAC)
1. Open `http://127.0.0.1:8000/admin/reports` (or your domain's `/admin/reports`).
2. Paste `ADMIN_SYNC_KEY` to sign in as `owner`.
3. In the **Key Management** tab, issue individual revocable keys bound to each moderator's signature:
   - **`senior_admin`**: Review reports, inspect audit logs, manage verified-clean whitelists, and revoke records.
   - **`reviewer`**: Approve/reject community reports and add manual entries (cannot manage whitelists or revoke records).
   - **`triage_viewer`**: Read-only access to pending reports with ability to add triage notes.
4. For local testing, you can optionally set `TEST_REVIEW_KEY` and `TEST_REVIEW_KEY_ROLE=senior_admin` (or `reviewer` / `triage_viewer`) in `.env`.

</details>

<details>
<summary><strong>🩺 First-Time Startup Troubleshooting (FAQ)</strong></summary>

| Symptom / Error Message | Cause | Resolution |
| :--- | :--- | :--- |
| **`HTTP 401: ClientIp country doesn't match`** | `rememberMeTicket` is geo-locked and the server IP country differs from where the ticket was issued | Re-issue the ticket from the same region as the host server, update `.env`, and delete stale `data/local_session.json` |
| **`HTTP 401: Nonce was not found` or `Ticket is invalid`** | (1) Multiple instances sharing one account ticket; (2) clicked "Sign Out" after capturing; (3) trailing whitespace in `.env` | Keep one account per instance, close the browser tab without signing out, and check `UBI_REMEMBER_ME_TICKET` formatting |
| **`ModuleNotFoundError` or `ImportError: socksio`** | Virtual environment not activated, or SOCKS proxy dependency missing | Activate `.venv` and run `pip install -r requirements.txt` (or `pip install "httpx[socks]"`) |
| **`Address already in use` (port 8000 conflict)** | Another process is already listening on port 8000 | Use another port, e.g., `uvicorn web.app:app --host 127.0.0.1 --port 8080` |
| **Local `/auth` fails to launch browser (Playwright error)** | Playwright Chromium binary is not installed | Run `playwright install chromium`, or use Method 2 (pure browser F12 capture) above |
| **`/auth` returns `403` or is hidden in Cloud Mode** | Expected hardening: `DEPLOY_MODE=cloud` hides and locks `/auth` from public visitors | Sign in at `/admin/reports` with your `owner` key first to access `/auth` |

</details>

---

## Data Attribution, Credits & License

- **Unofficial Project**: SHD-Audit is an unofficial open-source project and is not affiliated with, endorsed by, or connected to Ubisoft Entertainment or Massive Entertainment. All game titles, trademarks, and raw statistics belong to their respective owners.
- **Daily / Weekly Targeted Loot & Guide Widget Data Source**: [ProtoTrack.gg](https://prototrack.gg/) (targeted loot & guide widget data only; not used for player stats)
- **Shooting Benchmark Reference**: [alexanderthegreat96/isac-ml](https://github.com/alexanderthegreat96/isac-ml) (MIT License, 178,543 shooting sample reference; shooting metrics only, excluding XP/loot/DZ)
- **License**: [MIT License](LICENSE)
