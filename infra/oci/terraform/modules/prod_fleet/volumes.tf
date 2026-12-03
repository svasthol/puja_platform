resource "oci_core_volume" "db_data" {
  for_each = var.enable_compute && var.enable_network ? {
    for name, h in local.fleet_hosts : name => h if h.role == "database"
  } : {}

  compartment_id      = var.compartment_id
  availability_domain = local.ad_name
  display_name          = "${each.key}-postgresql-data"
  size_in_gbs           = var.db_data_volume_gb
  vpus_per_gb           = var.db_volume_vpus_per_gb
}

resource "oci_core_volume_attachment" "db_data" {
  for_each = oci_core_volume.db_data

  attachment_type = "paravirtualized"
  instance_id       = oci_core_instance.fleet[each.key].id
  volume_id         = each.value.id
}