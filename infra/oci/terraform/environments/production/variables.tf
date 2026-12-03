variable "region" {
  type    = string
  default = "ap-hyderabad-1"
}

variable "tenancy_ocid" { type = string }
variable "user_ocid" { type = string }
variable "fingerprint" { type = string }
variable "private_key_path" { type = string }
variable "private_key_password" {
  type      = string
  default   = null
  sensitive = true
}

variable "compartment_id" {
  type        = string
  description = "mana-guruji-production compartment."
}

variable "ssh_public_key" {
  type      = string
  sensitive = true
}

variable "ssh_ingress_cidrs" {
  type        = list(string)
  default     = []
  description = "Empty = no public SSH; use OCI Bastion (recommended)."
}

variable "assign_public_ip_app_1" {
  type    = bool
  default = false
}

variable "lb_certificate_id" {
  type        = string
  default     = null
  description = "Set after OCI Certificates / TLS import for HTTPS listener."
}

variable "enable_load_balancer" {
  type    = bool
  default = true
}

variable "enable_compute" {
  type    = bool
  default = true
}

variable "enable_network" {
  type    = bool
  default = true
}

variable "enable_object_storage_buckets" {
  type    = bool
  default = true
}

variable "pg_backups_retention_days" {
  type        = number
  default     = 35
  description = "Object lifecycle DELETE after N days on mana-guruji-prod-pg-backups (G-COST-3)."
}

variable "enable_bastion" {
  type        = bool
  default     = false
}

variable "bastion_client_cidr_allow_list" {
  type        = list(string)
  default     = []
  description = "Your public IP /32 for Bastion sessions."
}