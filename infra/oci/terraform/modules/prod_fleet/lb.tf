resource "oci_core_public_ip" "lb_reserved" {
  count = var.enable_load_balancer && var.enable_network && var.enable_reserved_lb_ip ? 1 : 0

  compartment_id = var.compartment_id
  lifetime       = "RESERVED"
  display_name   = "${var.display_name_prefix}-lb-ip"
}

resource "oci_load_balancer_load_balancer" "flex" {
  count = var.enable_load_balancer && var.enable_network ? 1 : 0

  compartment_id = var.compartment_id
  display_name   = "${var.display_name_prefix}-flb"
  shape          = "flexible"
  subnet_ids     = [oci_core_subnet.public[0].id]
  is_private     = false

  dynamic "reserved_ips" {
    for_each = var.enable_reserved_lb_ip && length(oci_core_public_ip.lb_reserved) > 0 ? [1] : []
    content {
      id = oci_core_public_ip.lb_reserved[0].id
    }
  }

  shape_details {
    minimum_bandwidth_in_mbps = var.lb_min_bandwidth_mbps
    maximum_bandwidth_in_mbps = var.lb_max_bandwidth_mbps
  }

  defined_tags  = {}
  freeform_tags = {
    "mana_guruji_environment" = "production"
    "mana_guruji_managed_by"  = "terraform"
    "g_cost_lb_cap_mbps"      = tostring(var.lb_max_bandwidth_mbps)
  }
}

resource "oci_load_balancer_backend_set" "api" {
  count = var.enable_load_balancer && var.enable_compute ? 1 : 0

  name             = "api-8000"
  load_balancer_id = oci_load_balancer_load_balancer.flex[0].id
  policy           = "ROUND_ROBIN"

  health_checker {
    protocol          = "HTTP"
    url_path          = var.lb_health_check_path
    port              = 8000
    interval_ms       = 10000
    timeout_in_millis = 3000
    retries           = 3
    return_code       = 200
  }
}

resource "oci_load_balancer_backend_set" "admin" {
  count = var.enable_load_balancer && var.enable_compute ? 1 : 0

  name             = "admin-3000"
  load_balancer_id = oci_load_balancer_load_balancer.flex[0].id
  policy           = "ROUND_ROBIN"

  health_checker {
    protocol          = "HTTP"
    url_path          = "/"
    port              = 3000
    interval_ms       = 15000
    timeout_in_millis = 3000
    retries           = 3
    return_code       = 200
  }
}

resource "oci_load_balancer_listener" "https_api" {
  count = var.enable_load_balancer && var.lb_certificate_id != null ? 1 : 0

  load_balancer_id         = oci_load_balancer_load_balancer.flex[0].id
  name                     = "https-api"
  default_backend_set_name = oci_load_balancer_backend_set.api[0].name
  port                     = 443
  protocol                 = "HTTP"

  ssl_configuration {
    certificate_ids           = [var.lb_certificate_id]
    verify_peer_certificate = false
  }
}

resource "oci_load_balancer_backend" "api_app" {
  for_each = var.enable_load_balancer && var.enable_compute ? {
    for k, v in oci_core_instance.fleet : k => v if startswith(k, "app-")
  } : {}

  load_balancer_id = oci_load_balancer_load_balancer.flex[0].id
  backendset_name  = oci_load_balancer_backend_set.api[0].name
  ip_address       = each.value.private_ip
  port             = 8000
  weight           = 1
  backup           = false
  drain            = false
  offline          = false
}

resource "oci_load_balancer_backend" "admin_app" {
  for_each = var.enable_load_balancer && var.enable_compute ? {
    for k, v in oci_core_instance.fleet : k => v if startswith(k, "app-")
  } : {}

  load_balancer_id = oci_load_balancer_load_balancer.flex[0].id
  backendset_name  = oci_load_balancer_backend_set.admin[0].name
  ip_address       = each.value.private_ip
  port             = 3000
  weight           = 1
  backup           = false
  drain            = false
  offline          = false
}