# Compliance Checker

Free website accessibility checker for **mdutools.com**. Enter a page address and choose where your visitors
are; the page is opened in headless Chromium, tested with [axe-core](https://github.com/dequelabs/axe-core),
and every WCAG success criterion at level A and AA gets a result:

| Result | Meaning |
|---|---|
| **Failed** | An automated check found a problem (with the elements and how to fix them) |
| **Needs review** | axe found something it can't judge on its own |
| **Passed automated checks** | The automated checks for it passed (it can still fail a manual test) |
| **Check manually** | No automated test exists for it |

The region sets the WCAG version: US, EU and Canada (federal) → 2.1 AA, Ontario → 2.0 AA, UK, Australia and
"Other" → 2.2 AA. The law summaries are in `api/data/regions.json`, the criteria in `api/data/wcag.json`.

Same layout as the homelab stacks, so it runs the same way at home and on the public server.

| Container | What | Port |
|---|---|---|
| `compliance-web` | nginx: the page (`site/`), `/api/` proxy, per-IP rate limits, security headers | `WEB_PORT` (8095) at home; none in production |
| `compliance-api` | FastAPI + Playwright (Chromium) + axe-core (`api/`) | none |
| `compliance-caddy` | **Production only** (`compose.prod.yaml`): HTTPS with automatic Let's Encrypt certificates | 80, 443 |

## Run it (home server or any machine with Docker)

```bash
cd ~/dev/compliance-checker
cp .env.example .env            # optional – everything has a default
docker compose up -d --build    # http://<host>:8095
docker compose logs -f api
docker compose down
```

On the home server it's also wired into the homelab as `~/homelab/stacks/compliance` (port 8095, dashboard tile).

## Deploy to the public server

First-time server setup: **[docs/SERVER.md](docs/SERVER.md)**. After that, every deploy is:

```bash
ssh deploy@<server> 'cd ~/compliance-checker && ./deploy.sh'
```

`deploy.sh` pulls the latest `main`, rebuilds, restarts with `compose.prod.yaml` (Caddy + HTTPS) and checks
that `https://$DOMAIN/api/health` answers.

## Settings (`.env`, git-ignored)

| Setting | Default | What |
|---|---|---|
| `DOMAIN` | – | Production only, required: the domain Caddy serves (`www.` redirects to it) |
| `WEB_PORT` | `8095` | Home/local only: host port for the page |
| `MAX_CONCURRENT_SCANS` | `2` | Scans at the same time (each Chromium page uses ~300–600 MB) |
| `MAX_QUEUED_SCANS` | `10` | Waiting scans before the API answers "busy" (503) |
| `QUEUE_WAIT_SECONDS` | `60` | How long a scan may wait for a free slot |
| `SCAN_TIMEOUT_SECONDS` | `90` | Hard limit for one scan |

Rate limits are in `nginx/compliance.conf`: about 4 scans a minute per IP (short bursts allowed), answered
with 429 beyond that.

## Security

The scanner opens any address people type in, so it must never reach anything private:

- **Every connection Chromium makes goes through a filtering proxy** inside the API (`api/netguard.py`): the
  page itself, redirects, iframes, images, scripts and websockets. The proxy resolves each host itself, refuses
  anything that isn't a public address (localhost, private and Docker networks, the home LAN, Tailscale's
  100.64/10, cloud metadata 169.254.169.254, IPv6 local ranges, IPv4-mapped tricks) and connects to the exact IP
  it checked, so DNS can't change in between. WebRTC UDP is turned off.
- If a page redirects to a refused address, the scan reports an error instead of scanning the error page.
- Only ports 80, 443, 8080 and 8443 can be entered; no `user:password@` addresses.
- The API has no host port and runs as an unprivileged user with `no-new-privileges`, CPU and memory limits.
- The page uses a strict Content-Security-Policy and inserts everything from scanned sites as text, never HTML.
- **Privacy:** no cookies, no analytics, nothing stored. Logs keep only the scanned host name.

## Updating

- **Playwright/Chromium:** change the image tag in `api/Dockerfile` and `playwright==` in `api/requirements.txt`
  together (they must match), then rebuild.
- **axe-core:** replace `api/vendor/axe.min.js` (`npm pack axe-core@<version>`, take `package/axe.min.js`).
- **Laws / regions:** edit `api/data/regions.json`, then `docker compose up -d --build api`.

## Limits

Automated tools find only part of WCAG problems (typically 30–40%); the page says so. One page per scan,
no pages behind a login.
