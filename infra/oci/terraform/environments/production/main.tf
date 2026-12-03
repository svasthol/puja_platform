# Production Option B fleet — SSOT: infra/oci/fleet.launch.yaml
# Guide: spec/plans/OCI_PROD_TERRAFORM.md

module "prod_fleet" {
  source = "../../modules/prod_fleet"

  compartment_id    = var.compartment_id
  tenancy_ocid      = var.tenancy_ocid
  region            = var.region
  ssh_public_key    = var.ssh_public_key
  ssh_ingress_cidrs = var.ssh_ingress_cidrs

  assign_public_ip_app_1 = var.assign_public_ip_app_1
  lb_certificate_id      = var.lb_certificate_id

  enable_load_balancer            = var.enable_load_balancer
  enable_compute                  = var.enable_compute
  enable_network                  = var.enable_network
  enable_object_storage_buckets   = var.enable_object_storage_buckets
  pg_backups_retention_days       = var.pg_backups_retention_days

  enable_bastion                  = var.enable_bastion
  bastion_client_cidr_allow_list    = var.bastion_client_cidr_allow_list

  # Cost locks (G-COST) — do not raise without ticket
  lb_min_bandwidth_mbps = 10
  lb_max_bandwidth_mbps = 10
  db_volume_vpus_per_gb = 10
}