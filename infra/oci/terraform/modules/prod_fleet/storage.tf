resource "oci_objectstorage_bucket" "kyc" {
  count = var.enable_object_storage_buckets ? 1 : 0

  compartment_id = var.compartment_id
  namespace      = local.os_namespace
  name           = "${var.display_name_prefix}-kyc"
  access_type    = "NoPublicAccess"
}

resource "oci_objectstorage_bucket" "catalog" {
  count = var.enable_object_storage_buckets ? 1 : 0

  compartment_id = var.compartment_id
  namespace      = local.os_namespace
  name           = "${var.display_name_prefix}-catalog"
  access_type    = "ObjectReadWithoutList"
}

resource "oci_objectstorage_bucket" "pg_backups" {
  count = var.enable_object_storage_buckets ? 1 : 0

  compartment_id = var.compartment_id
  namespace      = local.os_namespace
  name           = "${var.display_name_prefix}-pg-backups"
  access_type    = "NoPublicAccess"
}

resource "oci_objectstorage_object_lifecycle_policy" "pg_backups" {
  count = var.enable_object_storage_buckets ? 1 : 0

  depends_on = [oci_identity_policy.object_storage_lifecycle_service]

  namespace = local.os_namespace
  bucket    = oci_objectstorage_bucket.pg_backups[0].name

  rules {
    name        = "expire-old-backups"
    is_enabled  = true
    action      = "DELETE"
    target      = "objects"
    time_amount = var.pg_backups_retention_days
    time_unit   = "DAYS"

    # OCI returns empty filters; omitting this block causes perpetual plan drift.
    object_name_filter {
      inclusion_patterns = []
      exclusion_patterns = []
      inclusion_prefixes = []
    }
  }
}