output "fleet_private_ips" {
  value = module.prod_fleet.fleet_private_ips
}

output "fleet_fault_domains" {
  value = module.prod_fleet.fleet_fault_domains
}

output "reserved_public_ip" {
  value = module.prod_fleet.reserved_public_ip
}

output "load_balancer_id" {
  value = module.prod_fleet.load_balancer_id
}

output "bucket_names" {
  value = module.prod_fleet.bucket_names
}

output "bastion_id" {
  value       = module.prod_fleet.bastion_id
  description = "OCI Bastion OCID (P1-JUMP) — create Sessions in Console."
}