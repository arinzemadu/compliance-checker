# Public server setup (one time)

The public server runs the same way as the home server: Docker Compose, the same containers, plus Caddy
for HTTPS. These steps take about 30 minutes.

## 1. Get a server

- **Size:** 2 vCPU, 4 GB RAM, 40 GB disk or more. Chromium needs about 2 GB to be comfortable with 2 scans
  at once. 2 GB of RAM works with `MAX_CONCURRENT_SCANS=1`.
- **OS:** Ubuntu 24.04 LTS (the same family as the home server).
- **Where:** any VPS provider works, for example Hetzner Cloud, DigitalOcean or Linode. Pick a location
  near most of your visitors, for example London or Frankfurt for the UK and EU.
- Add your SSH public key when you create it (`cat ~/.ssh/id_ed25519.pub` on the home server; create one
  with `ssh-keygen -t ed25519` if there isn't one).

## 2. Point the domain at it

At your DNS provider for **mdutools.com**, add:

| Type | Name | Value |
|---|---|---|
| A | `@` | the server's IPv4 address |
| A | `www` | the same address |
| AAAA | `@` and `www` | the server's IPv6 address (optional) |

**This replaces whatever mdutools.com shows today**, including the Render-hosted version. Do it when the
server is ready (step 5). Caddy can only get certificates once DNS points at the server.

## 3. Secure the server

Log in as root (`ssh root@<ip>`), then:

```bash
# A normal user for deploys, with your SSH key
adduser --disabled-password --gecos "" deploy
usermod -aG sudo deploy
mkdir -p /home/deploy/.ssh && cp ~/.ssh/authorized_keys /home/deploy/.ssh/
chown -R deploy:deploy /home/deploy/.ssh && chmod 700 /home/deploy/.ssh
passwd deploy                       # needed for sudo

# SSH: keys only, no root login
sed -i 's/^#\?PasswordAuthentication .*/PasswordAuthentication no/; s/^#\?PermitRootLogin .*/PermitRootLogin no/' /etc/ssh/sshd_config
systemctl restart ssh

# Firewall: SSH, HTTP, HTTPS only
apt update && apt -y upgrade
apt -y install ufw unattended-upgrades fail2ban git
ufw allow OpenSSH && ufw allow 80/tcp && ufw allow 443/tcp && ufw allow 443/udp
ufw --force enable
dpkg-reconfigure -f noninteractive unattended-upgrades   # automatic security updates
```

In a **second terminal**, check that `ssh deploy@<ip>` works before you close the root session.

Note: Docker-published ports bypass UFW. That's fine here, because only Caddy publishes ports (80/443).
nginx and the API have none.

## 4. Install Docker

As `deploy`:

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker deploy && exit     # log in again so the group applies
```

## 5. Get the app running

```bash
# Private repo: first add the server's key (ssh-keygen -t ed25519; cat ~/.ssh/id_ed25519.pub) as a
# read-only Deploy key in GitHub → repo → Settings → Deploy keys.
git clone git@github.com:arinzemadu/compliance-checker.git ~/compliance-checker
cd ~/compliance-checker
cp .env.example .env && nano .env      # DOMAIN=mdutools.com (WEB_PORT isn't used here)
./deploy.sh
```

The first run builds the API image (a few minutes) and Caddy requests the certificates. Open
https://mdutools.com and run a scan.

## Everyday use

| Task | Command (on the server, in `~/compliance-checker`) |
|---|---|
| Deploy the latest `main` | `./deploy.sh` (or from home: `ssh deploy@<server> 'cd ~/compliance-checker && ./deploy.sh'`) |
| Logs | `docker compose -f compose.yaml -f compose.prod.yaml logs -f api` |
| Status | `docker compose -f compose.yaml -f compose.prod.yaml ps` |
| Stop | `docker compose -f compose.yaml -f compose.prod.yaml down` (certificates are kept in the `caddy-data` volume) |

## Retiring Render

When https://mdutools.com serves the new version, delete the Render services (frontend and
`compliance-checker-be`) in the Render dashboard.
