# P0-NSG — mirrors spec/plans/OCI_PROD_MANUAL_RUNBOOK.md §2 (enforced on VNICs)

resource "oci_core_network_security_group" "app" {
  count = var.enable_network ? 1 : 0

  compartment_id = var.compartment_id
  vcn_id         = oci_core_vcn.prod[0].id
  display_name   = "${var.display_name_prefix}-nsg-app"

  freeform_tags = {
    "mana_guruji_nsg_tier" = "app"
    "mana_guruji_nsg_note" = "app-1, app-2 VNICs; rules labeled in OCI console per OCI_PROD_NSG_MATRIX"
  }
}

resource "oci_core_network_security_group" "data" {
  count = var.enable_network ? 1 : 0

  compartment_id = var.compartment_id
  vcn_id         = oci_core_vcn.prod[0].id
  display_name   = "${var.display_name_prefix}-nsg-data"

  freeform_tags = {
    "mana_guruji_nsg_tier" = "data"
    "mana_guruji_nsg_note" = "db-1, db-2, cache-1 VNICs; see OCI_PROD_NSG_MATRIX"
  }
}

locals {
  nsg_app_id  = try(oci_core_network_security_group.app[0].id, null)
  nsg_data_id = try(oci_core_network_security_group.data[0].id, null)
}

# --- App tier: API :8000, Admin :3000 from VCN (LB reaches backends via private IP)

resource "oci_core_network_security_group_security_rule" "app_from_vcn_8000" {
  count = var.enable_network ? 1 : 0

  network_security_group_id = local.nsg_app_id
  description               = "LB-API: Flexible LB path → API HTTP :8000 from VCN"
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = var.vcn_cidr
  source_type               = "CIDR_BLOCK"
  tcp_options {
    destination_port_range {
      min = 8000
      max = 8000
    }
  }
}

resource "oci_core_network_security_group_security_rule" "app_from_vcn_3000" {
  count = var.enable_network ? 1 : 0

  network_security_group_id = local.nsg_app_id
  description               = "LB-ADM: Admin UI :3000 from VCN"
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = var.vcn_cidr
  source_type               = "CIDR_BLOCK"
  tcp_options {
    destination_port_range {
      min = 3000
      max = 3000
    }
  }
}

# Bastion Managed SSH lands on the target from an address in data-private (not your laptop public IP).
resource "oci_core_network_security_group_security_rule" "data_ssh_bastion_subnet" {
  count = var.enable_network && var.enable_bastion ? 1 : 0

  network_security_group_id = local.nsg_data_id
  description               = "SSH-BASTION: Managed SSH hop from data-private (Bastion endpoint) :22"
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = var.subnet_data_cidr
  source_type               = "CIDR_BLOCK"
  tcp_options {
    destination_port_range {
      min = 22
      max = 22
    }
  }
}

resource "oci_core_network_security_group_security_rule" "data_ssh" {
  for_each = var.enable_network ? { for cidr in var.ssh_ingress_cidrs : cidr => cidr } : {}

  network_security_group_id = local.nsg_data_id
  description               = "SSH-OPS: operator SSH :22 to data tier from ${each.value}"
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = each.value
  source_type               = "CIDR_BLOCK"
  tcp_options {
    destination_port_range {
      min = 22
      max = 22
    }
  }
}

resource "oci_core_network_security_group_security_rule" "app_ssh" {
  for_each = var.enable_network ? { for cidr in var.ssh_ingress_cidrs : cidr => cidr } : {}

  network_security_group_id = local.nsg_app_id
  description               = "SSH-OPS: operator SSH :22 to app tier from ${each.value}"
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = each.value
  source_type               = "CIDR_BLOCK"
  tcp_options {
    destination_port_range {
      min = 22
      max = 22
    }
  }
}

resource "oci_core_network_security_group_security_rule" "app_egress" {
  count = var.enable_network ? 1 : 0

  network_security_group_id = local.nsg_app_id
  description               = "Egress: app tier outbound (NAT, GitHub, webhooks)"
  direction                 = "EGRESS"
  protocol                  = "all"
  destination               = "0.0.0.0/0"
  destination_type          = "CIDR_BLOCK"
}

# App → DB, Redis, etcd, Sentinel, HAProxy peer

resource "oci_core_network_security_group_security_rule" "app_to_data_5432" {
  count = var.enable_network ? 1 : 0

  network_security_group_id = local.nsg_data_id
  description               = "PG-APP: app → Postgres/HAProxy :5432"
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = local.nsg_app_id
  source_type               = "NETWORK_SECURITY_GROUP"
  tcp_options {
    destination_port_range {
      min = 5432
      max = 5432
    }
  }
}

resource "oci_core_network_security_group_security_rule" "app_to_data_8008" {
  count = var.enable_network ? 1 : 0

  network_security_group_id = local.nsg_data_id
  description               = "PAT-REST-A: app → Patroni REST :8008"
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = local.nsg_app_id
  source_type               = "NETWORK_SECURITY_GROUP"
  tcp_options {
    destination_port_range {
      min = 8008
      max = 8008
    }
  }
}

resource "oci_core_network_security_group_security_rule" "app_redis_6379" {
  count = var.enable_network ? 1 : 0

  network_security_group_id = local.nsg_data_id
  description               = "REDIS-C: app → Redis primary on cache-1 :6379"
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = local.nsg_app_id
  source_type               = "NETWORK_SECURITY_GROUP"
  tcp_options {
    destination_port_range {
      min = 6379
      max = 6379
    }
  }
}

# etcd 2379/2380 among app + cache (data tier hosts cache; app has etcd)

resource "oci_core_network_security_group_security_rule" "etcd_client" {
  count = var.enable_network ? 1 : 0

  network_security_group_id = local.nsg_data_id
  description               = "ETCD-C-D: app → etcd client :2379 on data"
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = local.nsg_app_id
  source_type               = "NETWORK_SECURITY_GROUP"
  tcp_options {
    destination_port_range {
      min = 2379
      max = 2379
    }
  }
}

resource "oci_core_network_security_group_security_rule" "etcd_peer" {
  count = var.enable_network ? 1 : 0

  network_security_group_id = local.nsg_data_id
  description               = "ETCD-P-D: app → etcd peer :2380 on data"
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = local.nsg_app_id
  source_type               = "NETWORK_SECURITY_GROUP"
  tcp_options {
    destination_port_range {
      min = 2380
      max = 2380
    }
  }
}

resource "oci_core_network_security_group_security_rule" "patroni_etcd_2379" {
  count = var.enable_network ? 1 : 0

  network_security_group_id = local.nsg_data_id
  description               = "ETCD-D-D: Patroni db → etcd client :2379"
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = local.nsg_data_id
  source_type               = "NETWORK_SECURITY_GROUP"
  tcp_options {
    destination_port_range {
      min = 2379
      max = 2379
    }
  }
}

resource "oci_core_network_security_group_security_rule" "db_replication_5432" {
  count = var.enable_network ? 1 : 0

  network_security_group_id = local.nsg_data_id
  description               = "PG-REP: Patroni replication :5432 data↔data"
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = local.nsg_data_id
  source_type               = "NETWORK_SECURITY_GROUP"
  tcp_options {
    destination_port_range {
      min = 5432
      max = 5432
    }
  }
}

resource "oci_core_network_security_group_security_rule" "db_patroni_rest_8008" {
  count = var.enable_network ? 1 : 0

  network_security_group_id = local.nsg_data_id
  description               = "PAT-REST-D: Patroni REST :8008 data↔data"
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = local.nsg_data_id
  source_type               = "NETWORK_SECURITY_GROUP"
  tcp_options {
    destination_port_range {
      min = 8008
      max = 8008
    }
  }
}

resource "oci_core_network_security_group_security_rule" "sentinel_26379" {
  count = var.enable_network ? 1 : 0

  network_security_group_id = local.nsg_data_id
  description               = "SENT-A-D: app → Sentinel on data :26379"
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = local.nsg_app_id
  source_type               = "NETWORK_SECURITY_GROUP"
  tcp_options {
    destination_port_range {
      min = 26379
      max = 26379
    }
  }
}

resource "oci_core_network_security_group_security_rule" "app_haproxy_5000" {
  count = var.enable_network ? 1 : 0

  network_security_group_id = local.nsg_app_id
  description               = "HAPXY: app HAProxy mesh :5000"
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = local.nsg_app_id
  source_type               = "NETWORK_SECURITY_GROUP"
  tcp_options {
    destination_port_range {
      min = 5000
      max = 5000
    }
  }
}

resource "oci_core_network_security_group_security_rule" "data_egress" {
  count = var.enable_network ? 1 : 0

  network_security_group_id = local.nsg_data_id
  description               = "Egress: data tier outbound (backups, OSN, patches)"
  direction                 = "EGRESS"
  protocol                  = "all"
  destination               = "0.0.0.0/0"
  destination_type          = "CIDR_BLOCK"
}

# Cache hosts also need app NSG rules for etcd on app nodes — attach both NSGs on cache/app as needed
# cache-1 uses data NSG; app nodes use app NSG. etcd on cache needs peer from app NSG → add ingress on data from app for 2380 on app nsg target.

resource "oci_core_network_security_group_security_rule" "app_etcd_from_data" {
  count = var.enable_network ? 1 : 0

  network_security_group_id = local.nsg_app_id
  description               = "ETCD-D-A: data → etcd on app :2379-2380"
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = local.nsg_data_id
  source_type               = "NETWORK_SECURITY_GROUP"
  tcp_options {
    destination_port_range {
      min = 2379
      max = 2380
    }
  }
}

resource "oci_core_network_security_group_security_rule" "app_sentinel_from_data" {
  count = var.enable_network ? 1 : 0

  network_security_group_id = local.nsg_app_id
  description               = "SENT-D-A: data → Sentinel on app :26379"
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = local.nsg_data_id
  source_type               = "NETWORK_SECURITY_GROUP"
  tcp_options {
    destination_port_range {
      min = 26379
      max = 26379
    }
  }
}

# --- etcd / Sentinel / Redis / deploy mesh (P0-NSG) — see spec/plans/OCI_PROD_NSG_MATRIX.md

resource "oci_core_network_security_group_security_rule" "app_etcd_peer" {
  count = var.enable_network ? 1 : 0

  network_security_group_id = local.nsg_app_id
  description               = "ETCD-A-A: app↔app etcd raft :2379-2380"
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = local.nsg_app_id
  source_type               = "NETWORK_SECURITY_GROUP"
  tcp_options {
    destination_port_range {
      min = 2379
      max = 2380
    }
  }
}

resource "oci_core_network_security_group_security_rule" "app_sentinel_peer" {
  count = var.enable_network ? 1 : 0

  network_security_group_id = local.nsg_app_id
  description               = "SENT-A-A: app Sentinel mesh :26379"
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = local.nsg_app_id
  source_type               = "NETWORK_SECURITY_GROUP"
  tcp_options {
    destination_port_range {
      min = 26379
      max = 26379
    }
  }
}

resource "oci_core_network_security_group_security_rule" "etcd_peer_data" {
  count = var.enable_network ? 1 : 0

  network_security_group_id = local.nsg_data_id
  description               = "ETCD-D-D-P: etcd peer :2380 on data"
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = local.nsg_data_id
  source_type               = "NETWORK_SECURITY_GROUP"
  tcp_options {
    destination_port_range {
      min = 2380
      max = 2380
    }
  }
}

resource "oci_core_network_security_group_security_rule" "data_redis_app_replica" {
  count = var.enable_network ? 1 : 0

  network_security_group_id = local.nsg_app_id
  description               = "REDIS-R: cache-1 ↔ app-2 Redis replica :6379"
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = local.nsg_data_id
  source_type               = "NETWORK_SECURITY_GROUP"
  tcp_options {
    destination_port_range {
      min = 6379
      max = 6379
    }
  }
}

resource "oci_core_network_security_group_security_rule" "data_haproxy_5000" {
  count = var.enable_network ? 1 : 0

  network_security_group_id = local.nsg_app_id
  description               = "HAPXY-D: cache-1 runner → HAProxy migrate :5000"
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = local.nsg_data_id
  source_type               = "NETWORK_SECURITY_GROUP"
  tcp_options {
    destination_port_range {
      min = 5000
      max = 5000
    }
  }
}

resource "oci_core_network_security_group_security_rule" "data_ssh_app" {
  count = var.enable_network ? 1 : 0

  network_security_group_id = local.nsg_app_id
  description               = "SSH-DEP: cache-1 (data NSG) → app SSH deploy :22"
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = local.nsg_data_id
  source_type               = "NETWORK_SECURITY_GROUP"
  tcp_options {
    destination_port_range {
      min = 22
      max = 22
    }
  }
}

resource "oci_core_network_security_group_security_rule" "data_sentinel_mesh" {
  count = var.enable_network ? 1 : 0

  network_security_group_id = local.nsg_data_id
  description               = "SENT: Sentinel mesh on data tier :26379"
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = local.nsg_data_id
  source_type               = "NETWORK_SECURITY_GROUP"
  tcp_options {
    destination_port_range {
      min = 26379
      max = 26379
    }
  }
}
