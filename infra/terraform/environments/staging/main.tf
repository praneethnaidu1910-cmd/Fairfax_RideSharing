module "network" {
  source = "../../modules/network"

  name_prefix = var.name_prefix
}

module "ecr" {
  source = "../../modules/ecr"

  name_prefix = var.name_prefix
}

# rds, alb and ecs reference each other's security groups (rds's
# ingress and alb's egress both point at ecs's tasks security group;
# ecs's ingress/egress point back at alb's and rds's). That's not
# circular at the resource level -- each side only depends on the
# other's bare aws_security_group resource (created with zero rules of
# its own), never on a rule resource -- so Terraform can still order
# everything correctly. See each module's own security-group-id
# variable description.
module "rds" {
  source = "../../modules/rds"

  name_prefix               = var.name_prefix
  vpc_id                    = module.network.vpc_id
  private_subnet_ids        = module.network.private_subnet_ids
  allowed_security_group_id = module.ecs.tasks_security_group_id
}

module "alb" {
  source = "../../modules/alb"

  name_prefix                 = var.name_prefix
  vpc_id                      = module.network.vpc_id
  public_subnet_ids           = module.network.public_subnet_ids
  certificate_arn             = var.certificate_arn
  ecs_tasks_security_group_id = module.ecs.tasks_security_group_id
}

module "ecs" {
  source = "../../modules/ecs"

  name_prefix                = var.name_prefix
  vpc_id                     = module.network.vpc_id
  public_subnet_ids          = module.network.public_subnet_ids
  alb_security_group_id      = module.alb.security_group_id
  api_target_group_arn       = module.alb.api_target_group_arn
  rds_security_group_id      = module.rds.security_group_id
  rds_address                = module.rds.address
  rds_port                   = module.rds.port
  rds_db_name                = module.rds.db_name
  rds_master_username        = module.rds.master_username
  rds_master_user_secret_arn = module.rds.master_user_secret_arn
  ecr_repository_urls        = module.ecr.repository_urls
  image_tag                  = var.image_tag
  allowed_origins            = var.allowed_origins
}

module "frontend" {
  source = "../../modules/frontend"

  name_prefix     = var.name_prefix
  domain_name     = var.frontend_domain_name
  certificate_arn = var.frontend_certificate_arn
}

module "observability" {
  source = "../../modules/observability"

  name_prefix                         = var.name_prefix
  alb_arn_suffix                      = module.alb.alb_arn_suffix
  target_group_arn_suffix             = module.alb.api_target_group_arn_suffix
  rds_instance_id                     = module.rds.identifier
  alarm_email                         = var.alarm_email
  budget_amount_usd                   = var.budget_amount_usd
  budget_actual_threshold_percentages = var.budget_actual_threshold_percentages
}

# Comes after ecr/ecs/frontend, not before like the other modules --
# its deploy role is scoped against their outputs, so it genuinely
# depends on them (Terraform's graph doesn't care about file order, but
# a reader scanning top to bottom does).
module "iam" {
  source = "../../modules/iam"

  name_prefix                 = var.name_prefix
  terraform_state_bucket_name = var.terraform_state_bucket_name
  terraform_lock_table_name   = var.terraform_lock_table_name
  ecr_repository_arns         = module.ecr.repository_arns
  ecs_cluster_arn             = module.ecs.cluster_arn
  ecs_cluster_name            = module.ecs.cluster_name
  ecs_api_service_name        = module.ecs.api_service_name
  ecs_matcher_service_name    = module.ecs.matcher_service_name
  ecs_execution_role_arn      = module.ecs.execution_role_arn
  frontend_bucket_arn         = module.frontend.bucket_arn
  frontend_distribution_arn   = module.frontend.distribution_arn
}
