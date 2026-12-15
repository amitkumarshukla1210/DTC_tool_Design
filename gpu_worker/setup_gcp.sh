#!/usr/bin/env bash
# DTC GPU engine - one-time set-up of a Google Cloud GPU server (Ubuntu 22.04 + NVIDIA T4). Run it ON the server, once:
#
#   curl -sSL https://raw.githubusercontent.com/<owner>/<repo>/main/gpu_worker/setup_gcp.sh -o setup_gcp.sh   (or copy it)
#   sudo GITHUB_TOKEN=<read-only token> REPO=<owner>/<repo> API_KEY=<your secret key> bash setup_gcp.sh
#
# What it does (see GPU_SETUP_GUIDE.md):
#   1. installs Python, Gmsh, CalculiX, ffmpeg, the NVIDIA driver and CuPy (GPU ray casting)
#   2. clones the app from GitHub (private repo: the token is kept only on this server, in /etc/dtc-gpu/env)
#   3. a service that, at every boot, pulls the latest code, installs its requirements and starts the API (port 8200)
#   4. HTTPS with Caddy and a free sslip.io name made from the server's IP (certificate from Let's Encrypt, renewed by itself)
#   5. lets the service stop the machine (auto-off: 10 min without the laptop, 30 min without a job, never during a job)
# Run it again at any time: every step can be repeated.
set -euo pipefail

: "${REPO:?set REPO=<owner>/<repo>}"
: "${API_KEY:?set API_KEY=<a long secret key, the same one you paste in Admin -> GPU Settings>}"
BRANCH="${BRANCH:-main}"
APP_USER=dtc
APP_DIR=/opt/dtc
IP="$(curl -s -H 'Metadata-Flavor: Google' http://metadata.google.internal/computeMetadata/v1/instance/network-interfaces/0/access-configs/0/external-ip || curl -s https://api.ipify.org)"
HOST="${HOST:-${IP//./-}.sslip.io}"

echo "== 1. packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y git python3 python3-venv python3-pip gmsh calculix-ccx ffmpeg libgl1 libglu1-mesa libxrender1 \
  debian-keyring debian-archive-keyring apt-transport-https curl ubuntu-drivers-common
if ! command -v nvidia-smi >/dev/null; then ubuntu-drivers install --gpgpu || ubuntu-drivers autoinstall || true; fi

echo "== 2. the app"
id -u "$APP_USER" >/dev/null 2>&1 || useradd --system --create-home --shell /bin/bash "$APP_USER"
mkdir -p /etc/dtc-gpu
umask 077
cat > /etc/dtc-gpu/env <<ENV
DTC_GPU_API_KEY=${API_KEY}
DTC_GPU_HOST=127.0.0.1
DTC_GPU_PORT=8200
DTC_GPU_WORK=/home/${APP_USER}/dtc_gpu_jobs
DTC_GPU_SHUTDOWN_CMD=sudo /sbin/shutdown -h now
DTC_MODE=local
ENV
if [ -n "${GITHUB_TOKEN:-}" ]; then
  echo "https://x-access-token:${GITHUB_TOKEN}@github.com" > /etc/dtc-gpu/git-credentials
  chown "$APP_USER" /etc/dtc-gpu/git-credentials
fi
chmod 600 /etc/dtc-gpu/env
umask 022
if [ ! -d "$APP_DIR/.git" ]; then
  git -c credential.helper="store --file=/etc/dtc-gpu/git-credentials" clone --branch "$BRANCH" "https://github.com/${REPO}.git" "$APP_DIR"
fi
git -C "$APP_DIR" config credential.helper "store --file=/etc/dtc-gpu/git-credentials"
chown -R "$APP_USER" "$APP_DIR"
sudo -u "$APP_USER" python3 -m venv "$APP_DIR/.venv"
sudo -u "$APP_USER" "$APP_DIR/.venv/bin/pip" install -q --upgrade pip
sudo -u "$APP_USER" "$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"
sudo -u "$APP_USER" "$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements-gpu.txt" || echo "CuPy not installed: the ray casting runs on the CPU"

echo "== 3. start at every boot (pull the latest code first)"
cat > /usr/local/bin/dtc-gpu-start <<START
#!/usr/bin/env bash
cd ${APP_DIR}
git fetch -q origin ${BRANCH} && git reset -q --hard origin/${BRANCH} || echo "git pull failed: starting the code already here"
.venv/bin/pip install -q -r requirements.txt || true
exec .venv/bin/python -m gpu_worker.server
START
chmod 755 /usr/local/bin/dtc-gpu-start
cat > /etc/systemd/system/dtc-gpu.service <<UNIT
[Unit]
Description=DTC GPU engine
After=network-online.target
Wants=network-online.target
[Service]
User=${APP_USER}
EnvironmentFile=/etc/dtc-gpu/env
ExecStart=/usr/local/bin/dtc-gpu-start
Restart=on-failure
RestartSec=10
[Install]
WantedBy=multi-user.target
UNIT
echo "${APP_USER} ALL=(root) NOPASSWD: /sbin/shutdown" > /etc/sudoers.d/dtc-gpu
chmod 440 /etc/sudoers.d/dtc-gpu
systemctl daemon-reload
systemctl enable --now dtc-gpu

echo "== 4. HTTPS (Caddy)"
if ! command -v caddy >/dev/null; then
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' > /etc/apt/sources.list.d/caddy-stable.list
  apt-get update -y && apt-get install -y caddy
fi
cat > /etc/caddy/Caddyfile <<CADDY
${HOST} {
    reverse_proxy 127.0.0.1:8200
    request_body {
        max_size 500MB
    }
}
CADDY
systemctl enable caddy
systemctl restart caddy

echo
echo "Done. In the app on your laptop: Admin -> GPU Settings -> Google Cloud"
echo "   GPU server URL:  https://${HOST}"
echo "   API key:         the API_KEY you used above"
echo "Check here:  curl -s -H 'X-API-Key: <key>' https://${HOST}/health"
