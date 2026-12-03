# OCI Bastion — ops SSH to private fleet (P1-JUMP). Sessions created in Console/CLI.
# Targets data-private (cache-1, db-*); reach app-* via SSH hop from cache-1 (NSG SSH-DEP).
# SSOT: spec/plans/PROD_BASTION_SETUP.md

resource "oci_bastion_bastion" "prod" {
  count = var.enable_bastion && var.enable_network ? 1 : 0

  bastion_type    = "STANDARD"
  compartment_id  = var.compartment_id
  name            = "${var.display_name_prefix}-bastion"
  target_subnet_id = oci_core_subnet.data_private[0].id

  client_cidr_block_allow_list = var.bastion_client_cidr_allow_list
  max_session_ttl_in_seconds   = var.bastion_max_session_ttl_seconds

  freeform_tags = {
    "mana_guruji_environment" = "production"
    "mana_guruji_managed_by"  = "terraform"
  }
}