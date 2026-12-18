# T48 fixture configuration: the approved graph deployment's network, volumes and secret reference, modelled with
# OpenTofu's built-in terraform_data resource (no provider download). Synthetic zones and CIDRs only.
terraform {
  required_version = "= 1.10.7"
}

variable "neo4j_secret_ref" {
  type    = string
  default = "vault:kv/graph/neo4j-admin"
}

resource "terraform_data" "net_primary" {
  input = { kind = "network", role = "primary", zone = "eu-west-1a", cidr = "10.10.0.0/20", route_table = "rt-graph-primary" }
}

resource "terraform_data" "net_backup" {
  input = { kind = "network", role = "backup", zone = "eu-west-1b", cidr = "10.20.0.0/20", route_table = "rt-graph-backup" }
}

resource "terraform_data" "vol_primary" {
  input            = { kind = "volume", role = "primary", zone = "eu-west-1a", size_gb = 500 }
  triggers_replace = { zone = "eu-west-1a" }
  lifecycle {
    prevent_destroy = true
  }
}

resource "terraform_data" "vol_backup" {
  input            = { kind = "volume", role = "backup", zone = "eu-west-1b", size_gb = 500 }
  triggers_replace = { zone = "eu-west-1b" }
  lifecycle {
    prevent_destroy = true
  }
}

resource "terraform_data" "graph_auth" {
  input = { kind = "secret-ref", role = "primary", zone = "eu-west-1a", ref = var.neo4j_secret_ref }
}
