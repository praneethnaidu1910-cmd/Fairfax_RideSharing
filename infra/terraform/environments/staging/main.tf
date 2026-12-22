module "network" {
  source = "../../modules/network"

  name_prefix = var.name_prefix
}

module "ecr" {
  source = "../../modules/ecr"

  name_prefix = var.name_prefix
}
