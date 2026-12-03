resource "oci_core_vcn" "prod" {
  count = var.enable_network ? 1 : 0

  compartment_id = var.compartment_id
  cidr_blocks    = [var.vcn_cidr]
  display_name   = "${var.display_name_prefix}-vcn"
  dns_label      = "prdvnc"
}

resource "oci_core_internet_gateway" "igw" {
  count = var.enable_network ? 1 : 0

  compartment_id = var.compartment_id
  vcn_id         = oci_core_vcn.prod[0].id
  display_name   = "${var.display_name_prefix}-igw"
  enabled        = true
}

resource "oci_core_nat_gateway" "nat" {
  count = var.enable_network ? 1 : 0

  compartment_id = var.compartment_id
  vcn_id         = oci_core_vcn.prod[0].id
  display_name   = "${var.display_name_prefix}-nat"
}

resource "oci_core_service_gateway" "sgw" {
  count = var.enable_network ? 1 : 0

  compartment_id = var.compartment_id
  vcn_id         = oci_core_vcn.prod[0].id
  display_name   = "${var.display_name_prefix}-sgw"

  services {
    service_id = data.oci_core_services.all.services[0].id
  }
}

data "oci_core_services" "all" {
  filter {
    name   = "name"
    values = ["All .* Services In Oracle Services Network"]
    regex  = true
  }
}

resource "oci_core_route_table" "public" {
  count = var.enable_network ? 1 : 0

  compartment_id = var.compartment_id
  vcn_id         = oci_core_vcn.prod[0].id
  display_name   = "${var.display_name_prefix}-public-rt"

  route_rules {
    destination       = "0.0.0.0/0"
    destination_type  = "CIDR_BLOCK"
    network_entity_id = oci_core_internet_gateway.igw[0].id
  }
}

resource "oci_core_route_table" "private" {
  count = var.enable_network ? 1 : 0

  compartment_id = var.compartment_id
  vcn_id         = oci_core_vcn.prod[0].id
  display_name   = "${var.display_name_prefix}-private-rt"

  route_rules {
    destination       = "0.0.0.0/0"
    destination_type  = "CIDR_BLOCK"
    network_entity_id = oci_core_nat_gateway.nat[0].id
  }

  route_rules {
    destination       = data.oci_core_services.all.services[0].cidr_block
    destination_type  = "SERVICE_CIDR_BLOCK"
    network_entity_id = oci_core_service_gateway.sgw[0].id
  }
}

resource "oci_core_subnet" "public" {
  count = var.enable_network ? 1 : 0

  compartment_id             = var.compartment_id
  vcn_id                     = oci_core_vcn.prod[0].id
  cidr_block                 = var.subnet_public_cidr
  display_name               = "${var.display_name_prefix}-public"
  dns_label                  = "prdpub"
  prohibit_public_ip_on_vnic = false
  route_table_id             = oci_core_route_table.public[0].id
}

resource "oci_core_subnet" "app_private" {
  count = var.enable_network ? 1 : 0

  compartment_id             = var.compartment_id
  vcn_id                     = oci_core_vcn.prod[0].id
  cidr_block                 = var.subnet_app_cidr
  display_name               = "${var.display_name_prefix}-app-private"
  dns_label                  = "prdapp"
  prohibit_public_ip_on_vnic = true
  route_table_id             = oci_core_route_table.private[0].id
}

resource "oci_core_security_list" "data_private" {
  count = var.enable_network ? 1 : 0

  compartment_id = var.compartment_id
  vcn_id         = oci_core_vcn.prod[0].id
  display_name   = "${var.display_name_prefix}-data-private-sl"

  egress_security_rules {
    destination = "0.0.0.0/0"
    protocol    = "all"
  }

  ingress_security_rules {
    icmp_options {
      code = 4
      type = 3
    }
    protocol = "1"
    source   = "0.0.0.0/0"
  }

  ingress_security_rules {
    icmp_options {
      type = 3
    }
    protocol = "1"
    source   = var.vcn_cidr
  }

  dynamic "ingress_security_rules" {
    for_each = var.ssh_ingress_cidrs
    content {
      description = "SSH-OPS: operator / jump from ${ingress_security_rules.value}"
      protocol    = "6"
      source      = ingress_security_rules.value
      tcp_options {
        min = 22
        max = 22
      }
    }
  }

  dynamic "ingress_security_rules" {
    for_each = var.enable_bastion ? [var.subnet_data_cidr] : []
    content {
      description = "SSH-BASTION: Managed SSH from Bastion endpoint in data-private"
      protocol    = "6"
      source      = ingress_security_rules.value
      tcp_options {
        min = 22
        max = 22
      }
    }
  }
}

resource "oci_core_subnet" "data_private" {
  count = var.enable_network ? 1 : 0

  compartment_id             = var.compartment_id
  vcn_id                     = oci_core_vcn.prod[0].id
  cidr_block                 = var.subnet_data_cidr
  display_name               = "${var.display_name_prefix}-data-private"
  dns_label                  = "prddata"
  prohibit_public_ip_on_vnic = true
  route_table_id             = oci_core_route_table.private[0].id
  security_list_ids          = [oci_core_security_list.data_private[0].id]
}