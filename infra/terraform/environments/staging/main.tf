module "network" {
  source = "../../modules/network"

  name_prefix = var.name_prefix
}

module "ecr" {
  source = "../../modules/ecr"

  name_prefix = var.name_prefix
}

module "iam" {
  source = "../../modules/iam"

  name_prefix                 = var.name_prefix
  terraform_state_bucket_name = var.terraform_state_bucket_name
  terraform_lock_table_name   = var.terraform_lock_table_name
}

module "rds" {
  source = "../../modules/rds"

  name_prefix        = var.name_prefix
  vpc_id             = module.network.vpc_id
  private_subnet_ids = module.network.private_subnet_ids
  allowed_cidr_block = module.network.vpc_cidr_block
}

module "alb" {
  source = "../../modules/alb"

  name_prefix               = var.name_prefix
  vpc_id                    = module.network.vpc_id
  public_subnet_ids         = module.network.public_subnet_ids
  certificate_arn           = var.certificate_arn
  allowed_egress_cidr_block = module.network.vpc_cidr_block
}
