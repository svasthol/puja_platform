#!/usr/bin/env bash
# Redis primary on prod cache-1 — Docker CE + official Redis image (arm64).
# SSOT: spec/plans/OCI_REDIS_DOCKER_PROD.md
# Staging pattern: infra/oci/terraform/modules/staging_redis_micro/cloud-init/redis-docker.yaml.tftpl
set -euo pipefail

REDIS_IMAGE="${REDIS_IMAGE:-redis:7.2-alpine}"
REDIS_CONTAINER="${REDIS_CONTAINER:-mana-guruji-redis}"
REDIS_DATA_DIR="${REDIS_DATA_DIR:-/var/lib/mana-guruji/redis-docker}"
REDIS_MAXMEMORY="${REDIS_MAXMEMORY:-2gb}"
REDIS_REQUIREPASS_FILE="${REDIS_REQUIREPASS_FILE:-/etc/mana-guruji/redis.requirepass}"

log() { echo "[install_redis_docker_cache1] $*"; }

if [[ ! -f "$REDIS_REQUIREPASS_FILE" ]]; then
  log "ERROR: create ${REDIS_REQUIREPASS_FILE} (chmod 600, root) before install"
  log "  openssl rand -base64 32 | sudo tee ${REDIS_REQUIREPASS_FILE}"
  exit 1
fi

REDIS_PASSWORD="$(tr -d '\n' <"$REDIS_REQUIREPASS_FILE")"

sudo dnf -y install dnf-plugins-core curl
if [[ ! -f /etc/yum.repos.d/docker-ce.repo ]]; then
  sudo dnf config-manager --add-repo https://download.docker.com/linux/centos/docker-ce.repo
fi
sudo dnf -y install docker-ce docker-ce-cli containerd.io
sudo systemctl enable --now docker
sudo usermod -aG docker opc 2>/dev/null || true

sudo mkdir -p "$REDIS_DATA_DIR"
sudo chown root:root "$REDIS_DATA_DIR" && sudo chmod 700 "$REDIS_DATA_DIR"

log "Pull ${REDIS_IMAGE} (pin tag in fleet.launch.yaml for commercial/license review)"
sudo docker pull "$REDIS_IMAGE"
sudo docker rm -f "$REDIS_CONTAINER" 2>/dev/null || true

# Bind 6379 on all interfaces — protected by data NSG + requirepass (no public IP on cache-1).
sudo docker run -d --name "$REDIS_CONTAINER" --restart unless-stopped \
  -p 0.0.0.0:6379:6379 \
  -v "${REDIS_DATA_DIR}:/data" \
  "$REDIS_IMAGE" \
  redis-server \
  --appendonly yes \
  --appendfsync everysec \
  --maxmemory "$REDIS_MAXMEMORY" \
  --maxmemory-policy allkeys-lru \
  --requirepass "$REDIS_PASSWORD"

if sudo docker exec "$REDIS_CONTAINER" redis-cli -a "$REDIS_PASSWORD" ping | grep -q PONG; then
  log "OK — Redis PONG"
else
  log "ERROR: Redis did not respond"
  exit 1
fi

log "Set on app nodes: REDIS_URL=redis://:<password>@<cache-1-private-ip>:6379/0"
log "Docker Official Image: https://hub.docker.com/_/redis — pin ${REDIS_IMAGE} after license review"