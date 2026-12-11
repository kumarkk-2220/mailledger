#!/usr/bin/env bash
# One-time setup of an Oracle Cloud Always Free Ampere A1 VM (Ubuntu 24.04 arm64) for MailLedger.
# Run from the repository root as a sudo-capable user:   sudo bash deploy/oci/setup.sh myledger.duckdns.org
#
# What it does: installs Docker, opens ports 80/443 in the host firewall (Oracle images block them in
# iptables even when the VCN security list allows them), hardens SSH, enables unattended security updates
# and fail2ban, adds a 2 GB swap file, generates secrets and a .env for HTTPS on your domain.
set -euo pipefail

DOMAIN="${1:-}"
if [[ -z "$DOMAIN" ]]; then
  echo "usage: sudo bash deploy/oci/setup.sh <your-domain>   (e.g. myledger.duckdns.org)" >&2
  exit 1
fi
if [[ $EUID -ne 0 ]]; then echo "run with sudo" >&2; exit 1; fi
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
OWNER="${SUDO_USER:-ubuntu}"

echo "==> packages"
apt-get update -y
DEBIAN_FRONTEND=noninteractive apt-get install -y docker.io docker-compose-v2 unattended-upgrades fail2ban \
  iptables-persistent age rclone openssl
systemctl enable --now docker
usermod -aG docker "$OWNER"

echo "==> firewall: allow 80/443 (insert before Oracle's default REJECT rule)"
for port in 80 443; do
  iptables -C INPUT -p tcp --dport "$port" -m state --state NEW -j ACCEPT 2>/dev/null \
    || iptables -I INPUT 6 -p tcp --dport "$port" -m state --state NEW -j ACCEPT
done
netfilter-persistent save
echo "    Also add ingress rules for TCP 80 and 443 in the OCI console: VCN -> Security List."

echo "==> SSH: keys only"
sed -i -E 's/^#?PasswordAuthentication .*/PasswordAuthentication no/; s/^#?PermitRootLogin .*/PermitRootLogin no/' /etc/ssh/sshd_config
systemctl reload ssh || systemctl reload sshd || true

echo "==> automatic security updates + fail2ban"
dpkg-reconfigure -f noninteractive unattended-upgrades
systemctl enable --now fail2ban

echo "==> 2 GB swap (headroom for model loading)"
if ! swapon --show | grep -q /swapfile; then
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

echo "==> secrets and configuration"
cd "$REPO"
install -d -m 700 -o "$OWNER" secrets
[[ -s secrets/fernet_keys ]] || python3 -c "import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode())" > secrets/fernet_keys
[[ -s secrets/jwt_secret ]] || openssl rand -hex 32 > secrets/jwt_secret
chmod 600 secrets/*; chown "$OWNER" secrets/*
[[ -f config/settings.yaml ]] || cp deploy/oci/settings.oci.yaml config/settings.yaml
if [[ ! -f .env ]]; then
  cp .env.example .env
  sed -i -E "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$(openssl rand -hex 24)|; \
    s|^SITE_ADDRESS=.*|SITE_ADDRESS=$DOMAIN|; s|^HTTP_PORT=.*|HTTP_PORT=80|; s|^HTTPS_PORT=.*|HTTPS_PORT=443|; \
    s|^MAILLEDGER__APP__BASE_URL=.*|MAILLEDGER__APP__BASE_URL=https://$DOMAIN|; \
    s|^MAILLEDGER__SECURITY__COOKIE_SECURE=.*|MAILLEDGER__SECURITY__COOKIE_SECURE=true|" .env
  chmod 600 .env; chown "$OWNER" .env
fi

cat <<EOF

Done. Next steps:
  1. Log out and back in (docker group), then:
       cd $REPO && make up-oci
  2. Open https://$DOMAIN and create the first (admin) account.
  3. IMPORTANT: copy secrets/fernet_keys into your password manager. Without it, stored mailbox
     credentials in a restored backup cannot be decrypted (you would just reconnect mailboxes).
  4. Optional nightly backups: see deploy/oci/backup.sh header.
EOF
