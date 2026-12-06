🌐 [繁體中文](README.md) | **English**

# SHD-Audit

> Open-Source Cross-Platform (PC / PSN / Xbox) Agent Stats Audit & Anomaly Analysis Tool for *Tom Clancy's The Division 2*

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.110%2B-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Live Demo](https://img.shields.io/badge/Live%20Demo-shd--audit1.com-FF6B00)](https://shd-audit1.com/?lang=en)
[![Bilingual UI](https://img.shields.io/badge/UI-English%20%7C%20%E7%B9%81%E9%AB%94%E4%B8%AD%E6%96%87-0EA5E9)](https://shd-audit1.com/?lang=en)

**SHD-Audit** is a lightweight, self-hostable **Python + FastAPI + SQLite (WAL mode)** web application for querying public *The Division 2* player statistics and surfacing transparent anomaly indicators. **Out of the box, it runs on a single machine with a single Ubisoft credential** and operates reliably on any personal PC or entry-level **1GB RAM Linux VPS**. All risk thresholds and anti-false-positive rules are defined openly in [`config/weights.yaml`](config/weights.yaml) so players and community moderators can review objective evidence instead of relying on opaque scores.

- **Live Demo (English)**: [https://shd-audit1.com/?lang=en](https://shd-audit1.com/?lang=en) (no login required; switchable between English and Traditional Chinese anytime)
- **Discord Bot & Automation API Docs**: [`docs/BOT_API.md`](docs/BOT_API.md)

---

## UI Preview

### Single Agent Audit, 4-Track Scoring & Population PR Benchmarks (Dark Mode)
![SHD-Audit English UI](docs/screenshots/home-en.png)

### One-Click PNG Report Export
![English PNG Report](docs/screenshots/report-card-en.png)

### A.N.N.A. Rogue Terminal Theme & Anonymized Channel Health Popover
![A.N.N.A. Rogue Terminal Theme (English)](docs/screenshots/anna-mode-en.png)
<sub>Note: Demo screenshots are captured from the public demo instance (scaled with optional multi-channel pooling for public traffic); standard self-hosted setups run out of the box with a single credential.</sub>

---

## Key Features

### Stats Lookup & Transparent Analysis
- **Cross-Platform Auto-Detection (PC / PSN / Xbox)**: Both Single Audit (`/`) and Batch Scan (`/batch`) support **automatic platform detection** (checks the 4-hour SQLite cache first; Xbox Gamertags containing spaces route directly to Xbox; all other IDs probe PC → PSN → Xbox in order, skip empty profiles without play history, and display the matched platform badge; if all platforms have zero play history, PII such as `profile_id` and `avatar_url` is masked). Batch Scan also supports multi-line paste, **automatic list noise cleaning & deduplication counter** (strips clan tags, list numbering, and duplicate IDs), retry for failed lookups, CSV export, and a **1v1 Side-by-Side Compare Modal**.
- **4-Track Public Scoring Rules & Key Metric `?` Tooltips**: Computes risk scores from [`config/weights.yaml`](config/weights.yaml) (Headshots/hr & Real Headshot Rate: 40 pts, Open World / Clan XP Rate: 20 pts, Kill & Output Efficiency: 30 pts, True PvP Anomaly: 10 pts), with built-in **Toxic DZ PvE Filter** and **Headshot Kill Integrity Flag**, plus objective `?` tooltips next to **Playtime, True Headshot Rate & HS/h, Critical Hit Rate, and Headshot Kill %**.
- **Population PR Benchmarks & 18 Playstyle Titles**: Computes percentile ranks (PR) against the local cached agent population and automatically awards 18 playstyle, faction, and veteran titles (such as *Skill / Oxidizer Build*, *Headhunter Sniper*, *All-Red DPS*, *Dark Zone Veteran*, etc.). Clicking any title opens the full trigger rule catalog.
- **Admin-Granted Permanent Custom Titles & Player ID Color Effects**: Supports awarding and inline-editing (`PATCH`) permanent, `profile_id`-bound custom titles from the admin panel—including 4 preset badge styles (Gold, Cyan, Purple, Crimson) plus **custom Solid, 2-Color Gradient, and 3-Color Holographic badges & Player ID color effects**—persisted independently of the 4-hour stats cache, pinned first on the player card, and synchronized across the web UI, 2x PNG report, and social share card.
- **Historical Snapshot Delta & Trends**: Throttles daily snapshots (`player_snapshots`), surfaces quick `vs. N days ago: +hours / +kills` deltas (`delta`) on the main card, and displays interval rate trends once multiple snapshots accumulate.

### Visuals, Report Export & Interactive UX
- **Traditional Chinese Default + Manual English Switch**: Defaults to Traditional Chinese (`zh-TW`) with a segmented language switcher in the navbar and shareable `?lang=en` URLs, covering all 4 public pages, drawers, modals, and Toast notifications.
- **URL Deep Links, Short UUID Copy & Keyboard Shortcuts**: Automatically updates the address bar to `?u=<ID>&p=<platform>` after lookup with a one-click **Copy Link** button, and lets users click the short UUID pill (`#xxxxxxxx`) to copy the full Ubisoft `profile_id`; stores up to 8 recent searches in `localStorage` with risk status dots and per-pill removal, and supports `/` to focus search and `Esc` to close modals/drawers.
- **Daily Escalation Targeted Loot Sidebar (`★ META` Highlights)**: Displayed as a sticky right sidebar on wide screens (`>= 1440px`) and a collapsible card on `< 1440px`. Polls and locally caches ProtoTrack.gg data and icons (zero hotlinking), aligns to the daily `16:00 UTC+8` reset countdown & smart refresh window, and highlights curated **★ META** gear/brand sets from `data/meta_loot.json` with role tooltips.
- **Bilingual 2x PNG Report Preview Modal & `1200×630` Social Share Card**: Pure client-side Canvas renders a 2x high-resolution PNG report and opens a preview modal (with one-click clipboard copy and download) matching the active UI language, alongside bilingual Discord Markdown summary copy. The backend Pillow renderer (`/api/card/{platform}/{player}.png`) also generates `1200×630` dynamic Open Graph social preview cards with real Ubisoft avatar compositing, dynamic headshot-anomaly slot replacement, and graceful fallback cards.
- **Dual Tactical Loading Animations & 3 Visual Themes**: Dark / Light mode toggle, randomized SHD Ring / ISAC Bar loading animations, **A.N.N.A. Rogue Terminal** theme (charcoal black + tactical crimson, keeping `CLEAN` ratings emerald green to avoid misreading, and supported in PNG report exports), plus **Hunter EMP Glitch** feedback on high-risk or confirmed-cheater profiles (strictly exempted for `verified_clean` whitelist entries).
- **Anonymized Service Channel Indicator & 3-Tier Maintenance Banner**: Shows live channel availability in the navbar; hovering or tapping reveals per-node health status, while automatically toggling a 3-tier maintenance banner (online / partial offline / all offline, previewable via `?preview_channel_status=partial|offline`). The public `/health` endpoint exposes only anonymous node numbers, health status, and region codes (e.g., `JP`, `TW`, `SG`)—never IPs or internal identifiers.

### Reliability, Optional Scaling & Security
- **4-Hour Cache, Single-Flight & Anti-Abuse Throttling**: Default **4-hour (240-minute)** cache shared between the web UI and `/api/bot/`, with a manual Force Refresh button protected by a 3-minute cooldown. Includes Single-Flight request coalescing and a `Semaphore(8)` upstream concurrency limit, global 3-second outbound interval, per-IP rate limiting, bidirectional 429/403 circuit breakers, and daily pruning of 30-day stale player cache rows with `PRAGMA optimize`.
- **Out-of-the-Box Single Channel + Optional Multi-Channel Pool**: **A single Ubisoft credential is all you need for self-hosting.** For high-traffic public deployments, optional extra accounts and SOCKS5 proxies can be configured in `.env` (supporting `UBI_PROXY_URL` on the primary channel and `UBI_ACC2`–`UBI_ACC10` for round-robin balancing, instant failover, daily staggered sliding renewal, Layer-2 HTTP Basic + TOTP 2FA auto re-login, and 25-minute proactive `rm_v1` rotation), plus optional Discord Webhook owner alerts and Monday 09:00 (UTC+8) weekly health reports.
- **External Bot & Automation API**: Exposes `GET /api/bot/player/{username}` and `POST /api/bot/reports` for external Discord bots or automation workflows (e.g., webhooks / n8n), secured with independent constant-time `X-Bot-Api-Key` auth and tiered rate limits completely isolated from admin privileges (see [`docs/BOT_API.md`](docs/BOT_API.md)).
- **Community Reports, RBAC Admin Panel & Cloud Hardening**: Supports public evidence submissions (`/report`) with automatic same-target grouping. `/admin/reports` enforces 4-tier RBAC (`owner`, `senior_admin`, `reviewer`, `triage_viewer`), verified-clean whitelists, `profile_id`-based username history tracking, and immutable audit logs. In `DEPLOY_MODE=cloud`, `/auth` is hidden from visitors and restricted to the `owner` key.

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
│   └── weights.yaml              # 4-track scoring rules & filter thresholds (hot-reloadable)
├── data/
│   └── meta_loot.json            # Daily targeted loot ★ META highlights & role tips
├── deploy/
│   ├── Caddyfile.example         # Caddy reverse proxy & automatic HTTPS template
│   ├── backup_db.sh              # SQLite WAL hot-backup & PRAGMA optimize script
│   ├── enable_caddy_https.sh     # Caddy installation helper script
│   ├── oracle_setup.sh           # Ubuntu VPS bootstrap deployment script
│   └── shd-audit.service         # systemd unit file (binds 127.0.0.1:8000 only)
├── docs/
│   ├── screenshots/              # README UI preview screenshots (EN & zh-TW)
│   └── BOT_API.md                # External Discord Bot REST API specification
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
│   ├── static/                   # i18n.js, fonts, card template, og-banner.png, loot icons & favicon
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
| `UBI_PROXY_URL` / `UBI_ACC2_*`–`UBI_ACC10_*` | *(empty)* / `false` | Optional scaling: primary proxy & multi-account / multi-proxy pool (not required for single-node) |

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
- **Recommended Stack**: `systemd` running `uvicorn` (`--host 127.0.0.1 --port 8000 --workers 1 --limit-concurrency 30`) + SQLite WAL + reverse proxy (e.g., **Caddy** for automatic HTTPS; templates provided in `deploy/`). When placed behind Cloudflare, the rate limiter automatically reads `CF-Connecting-IP`.
- **Scheduled Backups**: Pair `cron` with `deploy/backup_db.sh` for daily SQLite WAL online hot-backups and `PRAGMA optimize;`.
- **Ubisoft `rm_v1` Operational Notes**:
  1. **Geo-Lock Consistency**: `rememberMeTicket` (`rm_v1`) is bound to the country/region where it was issued. Ensure your initial browser login egress matches your VPS region; afterward, the 25-minute background scheduler handles rolling renewal automatically.
  2. **Single-Instance Rotation Rule**: `rm_v1` is single-use rolling (issuing a new ticket immediately invalidates the previous one). **Never share the same Ubisoft account ticket across multiple running instances**, or they will invalidate each other.

### 3. Optional Scaling: Multi-Account Proxy Pool & External Bot / Automation Integration
- **Multi-Channel Pool (Optional)**: Standard clan or personal deployments only need one credential. For high-concurrency public sites, optional `UBI_PROXY_URL` and `UBI_ACC2_*`–`UBI_ACC10_*` settings in `.env` let you attach extra accounts with dedicated SOCKS5 proxies, state files, and optional 2FA auto re-login (`TOTP_SECRET`) for round-robin balancing and instant failover while keeping `/health` limited to anonymous node numbers and region codes.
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

## Disclaimer & License

- **Unofficial Project**: SHD-Audit is an unofficial open-source project and is not affiliated with, endorsed by, or connected to Ubisoft Entertainment or Massive Entertainment. All game titles, trademarks, and raw statistics belong to their respective owners.
- **Reference Only**: All risk scores, population PR benchmarks, and playstyle titles are derived from public statistics and transparent thresholds. Results may be affected by game updates, high-difficulty modes, or official API counter quirks. **For research and community discussion only—never use a single automated score as sole proof for bans or accusations.**
