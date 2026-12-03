# Object lifecycle rules require the regional Object Storage service principal.
# Without this policy, PutObjectLifecyclePolicy returns 400-InsufficientServicePermissions.
# SSOT: OCI_OBJECT_STORAGE_IAM.md · G-COST-3

data "oci_identity_compartment" "compartment" {
  id = var.compartment_id
}

resource "oci_identity_policy" "object_storage_lifecycle_service" {
  count = var.enable_object_storage_buckets && var.enable_object_storage_lifecycle_service_policy ? 1 : 0

  compartment_id = var.tenancy_ocid
  name           = "${var.display_name_prefix}-os-lifecycle-${replace(var.region, "-", "")}"
  description    = "Allow objectstorage-${var.region} to run lifecycle rules in ${data.oci_identity_compartment.compartment.name} (G-COST-3)."

  statements = [
    "Allow service objectstorage-${var.region} to manage object-family in compartment ${data.oci_identity_compartment.compartment.name}",
  ]
}