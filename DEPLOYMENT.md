# AI Study Assistant — Production Deployment Guide

> **Locked Architecture (Free-Tier Only):**
> - **Frontend:** Cloudflare Pages (`https://<your-project>.pages.dev`)
> - **Backend:** Oracle Cloud Always Free ARM64 VM (`VM.Standard.A1.Flex`, **2 OCPU / 12 GB RAM**)
> - **Runtime:** Docker + Docker Compose (`gunicorn`, 1 worker / 4 threads, non-root `appuser`)
> - **Reverse Proxy & HTTPS:** Caddy 2 (`Let's Encrypt` auto-TLS)
> - **Persistent Storage:** Docker named volume `study_data` mounted to `/data` (`DATA_DIR=/data`)
> - **Backend Hostname:** DuckDNS (`https://<your-subdomain>.duckdns.org`)

> **Cost Warning:** Stay strictly on Always Free / Free tiers. **Never** click *Upgrade* in Oracle Cloud, never select paid shapes or paid add-ons, and confirm every Oracle resource displays the **`Always Free Eligible`** badge before provisioning.

---

## Architecture & SQLite Production Assessment

```text
Browser ──HTTPS──► Cloudflare Pages (React SPA + dist/_redirects)
   │
   └──HTTPS CORS──► DuckDNS A record ──► Oracle ARM64 VM (ports 80/443)
                                            └── Caddy (auto-HTTPS, 11 MB cap)
                                                  └── backend:5000 (private Docker network)
                                                        ├── Gunicorn (1 worker, 4 threads)
                                                        └── Volume study_data -> /data
                                                              ├── users.db (SQLite)
                                                              ├── uploads/<sha256(sub)>/<uuid>.pdf
                                                              ├── indexes/<sha256(sub)>/<uuid>/
                                                              └── hf_cache/ (MiniLM model cache)
```

### Is SQLite Suitable Here?
**Yes, for this single-instance MVP**, with clear operational rules:
- Backend runs **1 Gunicorn worker with 4 threads** (`wsgi.py`), avoiding multi-process SQLite write contention, loading PyTorch/`all-MiniLM-L6-v2` only once in RAM, and keeping the in-memory recommendation cache and rate limiter consistent across requests.
- Foreign-key cascades (`ON DELETE CASCADE`) and `PRAGMA busy_timeout = 5000;` are already enabled in `backend/db.py`.
- **Constraint:** Do **not** scale `backend` to multiple containers/workers against the same SQLite file. If traffic outgrows a single VM later, migrate to PostgreSQL and shared Redis/object storage.

---

## A. Oracle Cloud Always Free ARM64 VM Setup

1. Create/sign in to your Oracle Cloud Free Tier account *(card verification may be required during signup; Always Free resources incur \$0 when kept within limits)*.
2. Go to **Compute → Instances → Create instance**.
3. **Placement & Image:**
   - Choose **Canonical Ubuntu 22.04 LTS** or **Ubuntu 24.04 LTS** (`aarch64` / ARM).
4. **Shape (verify `Always Free Eligible` badge):**
   - Click **Change shape → Ampere → `VM.Standard.A1.Flex`**.
   - Set **OCPUs:** `2` and **Memory:** `12 GB` (well within Always Free Ampere quota of 4 OCPU / 24 GB total).
5. **Boot volume:**
   - Default `50 GB` (Always Free includes up to `200 GB` total block storage; leave headroom for Docker images, PyTorch/MiniLM cache ~1.5–2 GB, PDFs, FAISS indexes, and logs).
6. **Networking & SSH key:**
   - Generate or upload your SSH public key (**save the private key securely on your local machine; never commit it**).
   - Enable **Assign a public IPv4 address**.
7. **Security List / NSG inbound rules (minimal ports only):**
   | Source CIDR | Protocol | Destination Port | Purpose |
   |---|---|---|---|
   | `<YOUR_IP>/32` *(preferred)* or `0.0.0.0/0` | TCP | `22` | SSH administration |
   | `0.0.0.0/0` | TCP | `80` | Caddy HTTP-01 TLS challenge & HTTP→HTTPS redirect |
   | `0.0.0.0/0` | TCP | `443` | Caddy HTTPS API traffic |
   | `0.0.0.0/0` | UDP | `443` | HTTP/3 (optional; safe to omit if preferred) |
   - **Never** open port `5000` publicly.

8. Connect via SSH:
   ```bash
   ssh -i /path/to/your-key.pem ubuntu@<ORACLE_VM_PUBLIC_IP>
   ```

---

## B. DuckDNS & Cloudflare DNS / Proxy Reality Check

> **Important Technical Limitation — Read Before Configuring DNS:**
> DuckDNS owns the `duckdns.org` registrable domain. **Cloudflare cannot manage DNS or orange-cloud proxy a `*.duckdns.org` subdomain**, because Cloudflare requires moving nameservers for the parent domain (`duckdns.org`), which DuckDNS users do not control.
>
> **Valid, working free configuration (no broken TLS chain):**
> - **Frontend (`https://<your-project>.pages.dev`):** Hosted and TLS-terminated directly by **Cloudflare Pages**.
> - **Backend API (`https://<your-subdomain>.duckdns.org`):** DNS **A record** managed on **DuckDNS**, pointing directly to `<ORACLE_VM_PUBLIC_IP>`.
> - **HTTPS on Backend:** **Caddy** automatically obtains and renews a valid Let's Encrypt certificate on ports `80` and `443`.
> - *(If you later purchase a custom domain and delegate its nameservers to Cloudflare, you may proxy `api.yourdomain.com` through Cloudflare in **Full (strict)** SSL/TLS mode.)*

### Setup Steps
1. Sign in at `https://www.duckdns.org`.
2. Choose a subdomain (e.g., `my-study-api`) → your hostname is `<YOUR_DUCKDNS_SUBDOMAIN>.duckdns.org`.
3. Set its IPv4 address to `<ORACLE_VM_PUBLIC_IP>` and click **update ip**.
4. Verify DNS resolves before starting Caddy:
   ```bash
   dig +short <YOUR_DUCKDNS_SUBDOMAIN>.duckdns.org
   ```
5. **If the VM IP ever changes** (rare for reserved ephemeral/assigned IPs), update it in DuckDNS immediately (or set up DuckDNS's cron updater script using your private DuckDNS token stored outside Git).

---

## C. Oracle VM Server Installation & Launch

### 1. Install Docker Engine & Compose Plugin
```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl gnupg
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker "$USER"
# Log out and back in so the docker group takes effect.
```

### 2. Configure Host Firewall (`iptables` / `ufw`)
Oracle Ubuntu images include default `iptables` rules that block ports `80`/`443` even after opening the VCN Security List! Allow them explicitly:
```bash
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
sudo netfilter-persistent save
```
*(If `netfilter-persistent` is not installed, run `sudo apt-get install -y iptables-persistent` first.)*

### 3. Clone Repository & Configure Untracked Env Files
```bash
git clone https://github.com/RaghavChandak112404/AI-Study-Assistant.git
cd AI-Study-Assistant

# Root .env (DuckDNS hostname only — NO secrets)
cp .env.docker.example .env
nano .env
# Set: BACKEND_DOMAIN=<your-subdomain>.duckdns.org

# Backend .env (REAL secrets — NEVER commit)
cp backend/.env.example backend/.env
chmod 600 backend/.env
nano backend/.env
```

Fill in these **required** values in `backend/.env`:
| Variable | Value to Supply |
|---|---|
| `JWT_SECRET` | Random ≥32-char string (`python3 -c "import secrets; print(secrets.token_urlsafe(48))"`) |
| `GOOGLE_CLIENT_ID` | Your Google OAuth 2.0 Web Client ID (must match Cloudflare Pages `VITE_GOOGLE_CLIENT_ID`) |
| `GEMINI_API_KEY` | Your Google AI Studio Gemini API key |
| `CORS_ORIGINS` | `https://<your-project>.pages.dev` *(comma-separated if adding preview/custom origins; NO `*`, NO trailing slash)* |
| `FLASK_DEBUG` | `false` |

Optional values in `backend/.env`:
| Variable | Notes |
|---|---|
| `YOUTUBE_API_KEY` | Enables YouTube recommendations (blank = `not_configured`) |
| `TAVILY_API_KEY` | Enables Tavily web recommendations (blank = `not_configured`) |
| `GEMINI_MODEL` | Default: `gemini-3.5-flash-lite` |
| `GEMINI_TIMEOUT_SECONDS` | Default: `25` |
| `CHAT_STUDY_MAX_CONTEXT_CHARS` | Default: `14000` |
| `CHAT_STUDY_MAX_OUTPUT_TOKENS` | Default: `1400` |

### 4. Build & Start Services
```bash
docker compose up -d --build
docker compose ps
docker compose logs -f caddy backend
```

*(First build installs PyTorch/FAISS/sentence-transformers natively for ARM64 and may take 5–10 minutes on 2 OCPU. Subsequent builds reuse cached layers. The first PDF upload/chat downloads `all-MiniLM-L6-v2` into persistent `/data/hf_cache`.)*

### 5. Verify Health & HTTPS
```bash
# Public HTTPS health check through Caddy
curl -i https://<YOUR_DUCKDNS_SUBDOMAIN>.duckdns.org/health
# Expected: HTTP/2 200  {"status":"ok"}

# Verify port 5000 is NOT reachable externally
curl --max-time 3 http://<ORACLE_VM_PUBLIC_IP>:5000/health || echo "Good: internal port closed"
```

---

## D. Cloudflare Pages Frontend Deployment

1. Open **Cloudflare Dashboard → Workers & Pages → Create → Pages → Connect to Git**.
2. Select repository `RaghavChandak112404/AI-Study-Assistant` and branch `master`.
3. Configure **Build settings**:
   - **Root directory:** `frontend`
   - **Build command:** `npm run build`
   - **Build output directory:** `dist`
   - **Node version:** `22` (optional env var `NODE_VERSION=22`)
4. Configure **Environment variables (Production — public values ONLY):**
   | Variable | Value |
   |---|---|
   | `VITE_GOOGLE_CLIENT_ID` | Exact same Google OAuth Web Client ID as backend `GOOGLE_CLIENT_ID` |
   | `VITE_API_BASE_URL` | `https://<YOUR_DUCKDNS_SUBDOMAIN>.duckdns.org` *(no trailing slash)* |
   - **NEVER** put `GEMINI_API_KEY`, `TAVILY_API_KEY`, `YOUTUBE_API_KEY`, or `JWT_SECRET` in Cloudflare Pages!
5. **Preview environment variables:**
   - Set `VITE_GOOGLE_CLIENT_ID` and `VITE_API_BASE_URL` for Preview only if you explicitly add your preview origin(s) to both Google OAuth **Authorized JavaScript origins** and backend `CORS_ORIGINS`.
6. **SPA fallback & security headers:**
   - Already committed automatically via `frontend/public/_redirects` (`/* /index.html 200`) and `frontend/public/_headers` (copied into `dist/` by Vite). Refreshing `/library`, `/chat`, `/recommend`, or `/account` serves `index.html` cleanly.
7. **Google Cloud OAuth Console (Required):**
   - Go to **APIs & Services → Credentials → your Web OAuth 2.0 Client ID**.
   - Add to **Authorized JavaScript origins**:
     - `https://<your-project>.pages.dev`
     - Keep `http://localhost:5173` and `http://127.0.0.1:5173` for local development.
   - *(Google Identity Services ID-token flow uses JavaScript origins — no redirect URI is needed for the popup/button flow.)*

---

## E. Backups & Disaster Recovery

### What Must Be Backed Up
1. Docker volume **`study_data`** (`/data` inside container):
   - `users.db` *(SQLite database: users, documents, extracted pages, chunks, chat conversations & messages)*
   - `uploads/` *(original uploaded PDFs)*
   - `indexes/` *(per-document FAISS indexes & SHA-256 JSON manifests)*
   - *(Optional to skip `hf_cache/` during backups — it re-downloads automatically from Hugging Face.)*
2. Server-side **`.env`** and **`backend/.env`** *(store separately in a password manager / encrypted vault — **never** commit or store plaintext in public buckets!).*

### Inspect Persistent Volume
```bash
docker volume inspect ai-study-assistant_study_data
docker compose exec backend ls -lh /data /data/uploads /data/indexes
```
*(Exact volume prefix matches your cloned directory name; verify with `docker volume ls`.)*

### Safe Consistent Backup Command
Stop the backend briefly (or use SQLite's online `.backup` API) so `users.db` is never copied mid-write:
```bash
mkdir -p ~/backups
# 1. Hot-consistent SQLite backup + archive uploads & indexes (skipping hf_cache)
docker compose exec -T backend python -c "
import sqlite3, pathlib
src = sqlite3.connect('/data/users.db')
dst = sqlite3.connect('/data/users.db.bak')
src.backup(dst)
dst.close(); src.close()
"
docker run --rm \
  -v ai-study-assistant_study_data:/data:ro \
  -v ~/backups:/backup \
  alpine tar -czf /backup/study-data-$(date +%F).tar.gz \
    -C /data users.db.bak uploads indexes
docker compose exec -T backend rm -f /data/users.db.bak
```

### Verify the Backup
```bash
tar -tzf ~/backups/study-data-$(date +%F).tar.gz | head -n 20
# Test extracting to a temp dir & checking SQLite integrity:
mkdir -p /tmp/backup-check && tar -xzf ~/backups/study-data-$(date +%F).tar.gz -C /tmp/backup-check
sqlite3 /tmp/backup-check/users.db.bak "PRAGMA integrity_check;"
rm -rf /tmp/backup-check
```

### Copy Off-VM (Critical!)
Backups living only on the same VM do **not** survive VM termination or disk loss. Pull backups off-VM regularly to your local machine or encrypted personal storage:
```bash
scp -i /path/to/your-key.pem ubuntu@<ORACLE_VM_PUBLIC_IP>:~/backups/study-data-YYYY-MM-DD.tar.gz ./local-backups/
```

### Restore Procedure
```bash
docker compose stop backend
docker run --rm \
  -v ai-study-assistant_study_data:/data \
  -v ~/backups:/backup:ro \
  alpine sh -c "rm -rf /data/uploads /data/indexes /data/users.db && tar -xzf /backup/study-data-YYYY-MM-DD.tar.gz -C /data && mv /data/users.db.bak /data/users.db && chown -R 10001:10001 /data"
docker compose start backend
curl -i https://<YOUR_DUCKDNS_SUBDOMAIN>.duckdns.org/health
```

---

## F. Updates, Rollback & Troubleshooting

### Safe Update Procedure
1. **Back up first** (Section E) — especially before any schema/migration change!
2. Record current working image/commit:
   ```bash
   git rev-parse HEAD > ~/last-good-commit.txt
   docker tag ai-study-assistant-backend:local ai-study-assistant-backend:previous
   ```
3. Pull and rebuild (persistent `study_data` volume is **preserved** automatically):
   ```bash
   git pull --ff-only origin master
   docker compose build backend
   docker compose up -d
   docker compose ps
   curl -sf https://<YOUR_DUCKDNS_SUBDOMAIN>.duckdns.org/health
   ```

### Rollback Procedure
```bash
# Fast image rollback (if DB schema is still compatible)
docker tag ai-study-assistant-backend:previous ai-study-assistant-backend:local
docker compose up -d --no-build backend
curl -sf https://<YOUR_DUCKDNS_SUBDOMAIN>.duckdns.org/health

# If a DB migration must be reverted: restore the pre-update backup from Section E first.
```

### Common Troubleshooting
| Symptom | Check & Fix |
|---|---|
| Caddy TLS certificate failure | Confirm `dig +short <domain>` returns VM IP, ports `80` and `443` are open in **both** Oracle Security List **and** Ubuntu `iptables`, and inspect `docker compose logs caddy`. |
| CORS error in browser | Verify `CORS_ORIGINS` in `backend/.env` matches the exact `https://<project>.pages.dev` origin (no trailing slash), then `docker compose up -d --force-recreate backend`. |
| Google Sign-In rejected (`401`) | Confirm `VITE_GOOGLE_CLIENT_ID` (Pages) equals `GOOGLE_CLIENT_ID` (`backend/.env`), and the Pages origin is listed in Google OAuth **Authorized JavaScript origins**. |
| `backend` unhealthy / crashing | Run `docker compose logs --tail=100 backend` — usually a missing/short `JWT_SECRET`, missing `GOOGLE_CLIENT_ID`, or permission issue on `/data` (must be UID `10001`). |
| Disk full | Run `df -h`, prune old unused Docker build layers with `docker builder prune -f` and `docker image prune -f` (**never** run `docker volume prune`!). |
| OOM / slow first upload | Confirm `free -h` shows 12 GB RAM and `hf_cache` is persistent so `all-MiniLM-L6-v2` downloads only once. |

---

## Values You Must Supply Before Going Live
- `<ORACLE_VM_PUBLIC_IP>` — Oracle Always Free ARM64 VM public IPv4.
- `<YOUR_DUCKDNS_SUBDOMAIN>.duckdns.org` — DuckDNS hostname (`BACKEND_DOMAIN` in root `.env`).
- `<your-project>.pages.dev` — Cloudflare Pages production URL (`CORS_ORIGINS` in `backend/.env` & Google OAuth origins).
- `JWT_SECRET` — Newly generated random ≥32-char secret in server `backend/.env`.
- `GOOGLE_CLIENT_ID` / `VITE_GOOGLE_CLIENT_ID` — Web OAuth 2.0 Client ID.
- `GEMINI_API_KEY` — Gemini API key in server `backend/.env`.
- Optional: `YOUTUBE_API_KEY`, `TAVILY_API_KEY` in server `backend/.env`.
