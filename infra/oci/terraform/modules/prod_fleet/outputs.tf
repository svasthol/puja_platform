output "vcn_id" {
  value       = try(oci_core_vcn.prod[0].id, null)
  description = "Production VCN OCID."
}

output "fleet_private_ips" {
  value = {
    for k, v in oci_core_instance.fleet : k => v.private_ip
  }
  description = "Inventory worksheet private IPs."
}

output "fleet_fault_domains" {
  value = {
    for k, v in oci_core_instance.fleet : k => v.fault_domain
  }
  description = "P0-FD evidence after apply."
}

output "load_balancer_id" {
  value       = try(oci_load_balancer_load_balancer.flex[0].id, null)
}

output "reserved_public_ip" {
  value       = try(oci_core_public_ip.lb_reserved[0].ip_address, null)
  description = "Point api/admin DNS here (P1-LB-IP)."
}

output "object_storage_namespace" {
  value = local.os_namespace
}

output "bastion_id" {
  value       = try(oci_bastion_bastion.prod[0].id, null)
  description = "Create Managed SSH sessions in Console → Bastion → Sessions."
}

output "bucket_names" {
  value = var.enable_object_storage_buckets ? {
    kyc        = oci_objectstorage_bucket.kyc[0].name
    catalog    = oci_objectstorage_bucket.catalog[0].name
    pg_backups = oci_objectstorage_bucket.pg_backups[0].name
  } : {}
}