resource "oci_core_instance" "fleet" {
  for_each = var.enable_compute && var.enable_network ? local.fleet_hosts : {}

  compartment_id      = var.compartment_id
  availability_domain = local.ad_name
  fault_domain        = each.value.fault_domain
  display_name        = each.key
  shape               = var.shape

  shape_config {
    ocpus         = each.value.ocpus
    memory_in_gbs = each.value.memory_gb
  }

  create_vnic_details {
    subnet_id        = each.value.subnet_key == "app" ? oci_core_subnet.app_private[0].id : oci_core_subnet.data_private[0].id
    assign_public_ip = each.value.assign_public
    hostname_label   = replace(each.key, "_", "-")
    nsg_ids = compact([
      each.value.subnet_key == "app" ? local.nsg_app_id : local.nsg_data_id,
    ])
  }

  source_details {
    source_type             = "image"
    source_id               = local.image_id
    boot_volume_size_in_gbs = var.boot_volume_gb
  }

  metadata = {
    ssh_authorized_keys = var.ssh_public_key
  }

  dynamic "agent_config" {
    for_each = var.enable_bastion ? [1] : []
    content {
      plugins_config {
        desired_state = "ENABLED"
        name          = "Bastion"
      }
    }
  }

  freeform_tags = {
    "mana_guruji_environment" = "production"
    "mana_guruji_fleet_host"  = each.key
    "mana_guruji_fault_domain" = each.value.fault_domain
    "mana_guruji_managed_by"  = "terraform"
  }

  # OCI provider replaces instances when metadata.ssh_authorized_keys changes — avoid
  # wiping prod fleet. Rotate keys via Add-ProdFleetSshMetadata.ps1 / Console after create.
  lifecycle {
    ignore_changes = [metadata]
  }
}