# Host map — keep in sync with infra/oci/fleet.launch.yaml environments.production.hosts (P0-FD)

locals {
  ad_name = coalesce(
    var.availability_domain_name,
    data.oci_identity_availability_domains.ads.availability_domains[0].name
  )

  image_id = data.oci_core_images.ol_aarch64.images[0].id

  os_namespace = data.oci_objectstorage_namespace.ns.namespace

  # SSOT fleet (Option B corrected)
  fleet_hosts = {
    app-1 = {
      role           = "app"
      fault_domain   = "FAULT-DOMAIN-2"
      ocpus          = 2
      memory_gb      = 12
      subnet_key     = "app"
      assign_public  = var.assign_public_ip_app_1
    }
    app-2 = {
      role           = "app"
      fault_domain   = "FAULT-DOMAIN-3"
      ocpus          = 2
      memory_gb      = 12
      subnet_key     = "app"
      assign_public  = false
    }
    db-1 = {
      role           = "database"
      fault_domain   = "FAULT-DOMAIN-1"
      ocpus          = 2
      memory_gb      = 12
      subnet_key     = "data"
      assign_public  = false
    }
    db-2 = {
      role           = "database"
      fault_domain   = "FAULT-DOMAIN-2"
      ocpus          = 2
      memory_gb      = 12
      subnet_key     = "data"
      assign_public  = false
    }
    cache-1 = {
      role           = "cache"
      fault_domain   = "FAULT-DOMAIN-1"
      ocpus          = 1
      memory_gb      = 6
      subnet_key     = "data"
      assign_public  = false
    }
  }

}