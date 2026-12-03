# Redis on **cache-1** — Docker (commercial-safe pin)

**Install:** [`deploy/production/install_redis_docker_cache1.sh`](../../deploy/production/install_redis_docker_cache1.sh)  
**Replica:** app-2 (native `replicaof` or Redis config — **not** Docker on app-2 required; replica is read-only follower)  
**Staging proof:** E2 micro + same Docker CE pattern in `staging_redis_micro` cloud-init

---

## Why Docker on cache-1 (not yum `redis` package)

| Reason | Detail |
|--------|--------|
| **Version lock** | Same **Redis 7.2** line on arm64 as fleet YAML |
| **Staging validated** | OL9: use **Docker CE repo**, not `dnf install docker` (wrong package — lesson **L9**) |
| **Ops** | AOF on host volume `/var/lib/mana-guruji/redis-docker`; `docker restart` for upgrades |
| **Isolation** | Keeps Redis memory cgroup separate from etcd/Sentinel on same 6 GB host |

---

## Which image (commercial / Docker Hub)

| Choice | Notes |
|--------|--------|
| **Recommended pin** | `redis:7.2-alpine` — Docker **Verified Publisher** [_redis_](https://hub.docker.com/_/redis) |
| **License** | Redis **7.2** server remains **BSD-3-Clause** for typical use. **Redis 7.4+** uses RSALv2/SSPL — review with counsel before upgrade. **Do not** `latest` in prod. |
| **ARM64** | Official `redis` multi-arch — works on **cache-1** A1. |
| **Alternative** | [Valkey](https://hub.docker.com/valkey/valkey) (Linux Foundation) if you standardise on a non–Redis Ltd line later — SSOT change required. |

**Not IoT-specific:** you do **not** need a special “IoT” Redis image; standard server Redis in Docker is correct for this platform.

---

## Production settings (cache-1)

| Setting | Value | Why |
|---------|--------|-----|
| **AOF** | `appendonly yes` | Durability for Celery/RedBeat |
| **maxmemory** | **2gb** (tunable) | Leave ~4 GB headroom for OS + etcd + Sentinel + GitHub runner |
| **requirepass** | `/etc/mana-guruji/redis.requirepass` | NSG is not auth |
| **Bind** | `0.0.0.0:6379` | Private VCN only; no public IP on cache |
| **Persistence volume** | host path → `/data` | Survive container recreate |

---

## Install steps (after cache-1 VM exists)

```bash
sudo openssl rand -base64 32 | sudo tee /etc/mana-guruji/redis.requirepass
sudo chmod 600 /etc/mana-guruji/redis.requirepass
cd /opt/mana-guruji/src/puja_platform
chmod +x deploy/production/install_redis_docker_cache1.sh
sudo REDIS_IMAGE=redis:7.2-alpine ./deploy/production/install_redis_docker_cache1.sh
```

Then **app-2** replica + **Sentinel** triad per runbook §3.3–3.4 (still **manual/Ansible A4**).

---

## Gaps closed vs old runbook

| Before | After |
|--------|--------|
| “dnf install Redis 7” on cache | **Docker CE + pinned image** script |
| Staging-only cloud-init | **Explicit prod script** + license note |
| No password guidance | **requirepass** + `REDIS_URL` |

**Still open:** Sentinel does **not** auto-update app `REDIS_URL` on failover (P1-REDIS MVP) — manual re-point + restart workers.

---

## Change log

| Date | Change |
|------|--------|
| 2026-11-30 | Initial prod Redis Docker SSOT |