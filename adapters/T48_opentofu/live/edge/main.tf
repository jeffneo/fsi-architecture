# T48 edge configuration, planned against the state the happy configuration applied: the backup network moved into the
# primary's zone and route table, the backup volume's zone changed without prevent_destroy (forces replacement), and
# the admin password is passed as a value (sensitive, but it would still be written to state). Synthetic values only.
terraform {
  required_version = "= 1.10.7"
}

variable "neo4j_password" {
  type      = string
  sensitive = true
  default   = "t48-dummy-not-a-secret"
}

resource "terraform_data" "net_primary" {
  input = { kind = "network", role = "primary", zone = "eu-west-1a", cidr = "10.10.0.0/20", route_table = "rt-graph-primary" }
}

resource "terraform_data" "net_backup" {
  input = { kind = "network", role = "backup", zone = "eu-west-1a", cidr = "10.10.8.0/21", route_table = "rt-graph-primary" }
}

resource "terraform_data" "vol_primary" {
  input            = { kind = "volume", role = "primary", zone = "eu-west-1a", size_gb = 500 }
  triggers_replace = { zone = "eu-west-1a" }
  lifecycle {
    prevent_destroy = true
  }
}

resource "terraform_data" "vol_backup" {
  input            = { kind = "volume", role = "backup", zone = "eu-west-1c", size_gb = 500 }
  triggers_replace = { zone = "eu-west-1c" }
}

resource "terraform_data" "graph_auth" {
  input = { kind = "secret", role = "primary", zone = "eu-west-1a", value = var.neo4j_password }
}
