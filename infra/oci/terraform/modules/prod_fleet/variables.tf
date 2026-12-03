# Defaults aligned with infra/oci/fleet.launch.yaml (production) + spec/plans/OCI_COST_GUARDRAILS.md

variable "compartment_id" {
  type        = string
  description = "mana-guruji-production compartment OCID."
}

variable "tenancy_ocid" {
  type        = string
  description = "Tenancy OCID — hosts IAM policy for Object Storage lifecycle service principal."
}

variable "enable_object_storage_lifecycle_service_policy" {
  type        = bool
  default     = true
  description = "Create regional objectstorage-<region> service policy before lifecycle rules."
}

variable "display_name_prefix" {
  type        = string
  default     = "mana-guruji-prod"
}

variable "region" {
  type        = string
  default     = "ap-hyderabad-1"
}

variable "vcn_cidr" {
  type        = string
  default     = "10.50.0.0/16"
}

variable "subnet_public_cidr" {
  type        = string
  default     = "10.50.0.0/24"
}

variable "subnet_app_cidr" {
  type        = string
  default     = "10.50.1.0/24"
}

variable "subnet_data_cidr" {
  type        = string
  default     = "10.50.2.0/24"
}

variable "ssh_public_key" {
  type        = string
  sensitive   = true
  description = "opc SSH public key for all fleet instances."
}

variable "ssh_ingress_cidrs" {
  type        = list(string)
  default     = []
  description = "Operator / Bastion CIDRs for TCP/22 on app NSG (empty = no SSH ingress from internet)."
}

variable "assign_public_ip_app_1" {
  type        = bool
  default     = false
  description = "P1-JUMP: prefer OCI Bastion; only true if jumping via app-1 public IP."
}

variable "availability_domain_name" {
  type        = string
  default     = null
  description = "Pin AD (Hyderabad single AD). Null = first AD in compartment."
}

variable "operating_system_version" {
  type        = string
  default     = "9"
}

variable "shape" {
  type        = string
  default     = "VM.Standard.A1.Flex"
}

variable "boot_volume_gb" {
  type        = number
  default     = 50
}

variable "db_data_volume_gb" {
  type        = number
  default     = 100
}

variable "db_volume_vpus_per_gb" {
  type        = number
  default     = 10
  description = "G-COST: balanced 10 VPUs — never UHP without ticket."
}

variable "lb_min_bandwidth_mbps" {
  type        = number
  default     = 10
}

variable "lb_max_bandwidth_mbps" {
  type        = number
  default     = 10
}

variable "lb_health_check_path" {
  type        = string
  default     = "/health/live"
}

variable "lb_certificate_id" {
  type        = string
  default     = null
  description = "OCI Certificates or LB certificate OCID for HTTPS :443 listener. Null = LB/backends only (add listener later)."
}

variable "enable_reserved_lb_ip" {
  type        = bool
  default     = true
  description = "P1-LB-IP — reserved public IP for DNS stability."
}

variable "enable_load_balancer" {
  type        = bool
  default     = true
}

variable "enable_object_storage_buckets" {
  type        = bool
  default     = true
}

variable "pg_backups_retention_days" {
  type        = number
  default     = 35
  description = "G-COST-3 lifecycle on pg-backups bucket."
}

variable "enable_compute" {
  type        = bool
  default     = true
}

variable "enable_network" {
  type        = bool
  default     = true
}

variable "enable_bastion" {
  type        = bool
  default     = false
  description = "OCI Bastion + Bastion plugin on fleet VMs (P1-JUMP)."
}

variable "bastion_client_cidr_allow_list" {
  type        = list(string)
  default     = []
  description = "Client CIDRs allowed to open Bastion sessions (your home /32)."
}

variable "bastion_max_session_ttl_seconds" {
  type        = number
  default     = 10800
  description = "Max Bastion session lifetime (3h default)."
}