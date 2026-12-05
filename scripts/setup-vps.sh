#!/usr/bin/env bash
# scripts/setup-vps.sh
# NOTE: superseded for the deploy user by scripts/vps/ (no SSH, no docker group: it only owns the /srv checkouts).
# Run once on a fresh Hetzner/DigitalOcean Ubuntu 24.04 VPS as root.
# Usage: curl -fsSL https://raw.githubusercontent.com/.../setup-vps.sh | bash

set -euo pipefail

echo "==> Updating system packages..."
apt-get update && apt-get upgrade -y

echo "==> Installing Docker..."
curl -fsSL https://get.docker.com | sh
systemctl enable docker
systemctl start docker

echo "==> Installing docker compose plugin..."
apt-get install -y docker-compose-plugin

echo "==> Creating deploy user..."
useradd -m -s /usr/sbin/nologin deploy || echo "User 'deploy' already exists"
passwd -l deploy

echo "==> Creating app directories..."
mkdir -p /srv/engineerfamily-prod
mkdir -p /srv/engineerfamily-preprod
chown -R deploy:deploy /srv/engineerfamily-prod /srv/engineerfamily-preprod

echo "==> Configuring UFW firewall..."
apt-get install -y ufw
ufw default deny incoming
ufw default allow outgoing
ufw allow ssh
ufw allow http
ufw allow https
ufw --force enable

echo ""
echo "✅ VPS setup complete."
echo ""
echo "Next steps:"
echo "  1. Copy your .env file to /srv/engineerfamily-prod/.env"
echo "  2. Install scripts/vps/ (see its README)"
echo "  3. From the dev clone: make deploy-prod ref=<tag>"
echo ""
echo "Cloudflare Origin Rules (configure in Cloudflare dashboard):"
echo "  Rule 1: http.host eq 'preprod.engineerfamily.net' or http.host eq 'streamlit-preprod.engineerfamily.net' or http.host eq 'umami-preprod.engineerfamily.net' → Set origin port to 8080"
echo "  Rule 2: http.host eq 'engineerfamily.net' or http.host eq 'streamlit.engineerfamily.net' or http.host eq 'umami.engineerfamily.net' → Set origin port to 80 (default, may not need a rule)"
