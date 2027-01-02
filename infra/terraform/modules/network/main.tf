# VPC across 2 availability zones. Public subnets hold the ALB and the
# Fargate tasks (api/matcher/web); private subnets hold only RDS.
# Deliberately no NAT Gateway (docs/BUILD_PLAN.md Phase 5: "avoid a NAT
# Gateway unless I approve the cost") -- Fargate tasks get a public IP
# instead and reach ECR/CloudWatch over the internet directly, the same
# cost-saving tradeoff BUILD_PLAN.md calls for. Private subnets have no
# route to the internet at all; RDS doesn't need one.

data "aws_availability_zones" "available" {
  # checkov:skip=CKV_AWS_394: this module only ever uses the first
  # var.az_count (2) names from the result (see aws_subnet.public/private
  # below), so AWS adding a new AZ to the region doesn't change what gets
  # provisioned either way -- there's nothing to pin.
  state = "available"
}

resource "aws_vpc" "main" {
  cidr_block           = var.vpc_cidr
  enable_dns_support   = true
  enable_dns_hostnames = true

  tags = {
    Name = "${var.name_prefix}-vpc"
  }
}

resource "aws_internet_gateway" "main" {
  vpc_id = aws_vpc.main.id

  tags = {
    Name = "${var.name_prefix}-igw"
  }
}

resource "aws_subnet" "public" {
  count = var.az_count

  # checkov:skip=CKV_AWS_130: public IP on launch is the point of this
  # subnet -- it's what lets the ALB and the Fargate tasks
  # (api/matcher/web) reach the internet (ECR pulls, CloudWatch) without
  # a NAT Gateway, the cost tradeoff docs/BUILD_PLAN.md Phase 5
  # explicitly calls for. Nothing here is a database or otherwise meant
  # to be unreachable; the ALB's own security group (Phase 5's alb
  # module, not yet written) is what actually controls what can reach
  # these tasks, not subnet placement.
  vpc_id                  = aws_vpc.main.id
  cidr_block              = cidrsubnet(var.vpc_cidr, 4, count.index)
  availability_zone       = data.aws_availability_zones.available.names[count.index]
  map_public_ip_on_launch = true

  tags = {
    Name = "${var.name_prefix}-public-${count.index}"
    Tier = "public"
  }
}

resource "aws_subnet" "private" {
  count = var.az_count

  vpc_id            = aws_vpc.main.id
  cidr_block        = cidrsubnet(var.vpc_cidr, 4, var.az_count + count.index)
  availability_zone = data.aws_availability_zones.available.names[count.index]

  tags = {
    Name = "${var.name_prefix}-private-${count.index}"
    Tier = "private"
  }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.main.id

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.main.id
  }

  tags = {
    Name = "${var.name_prefix}-public-rt"
  }
}

resource "aws_route_table_association" "public" {
  count = var.az_count

  subnet_id      = aws_subnet.public[count.index].id
  route_table_id = aws_route_table.public.id
}

# No route added -- local-only (the VPC's implicit local route already
# covers subnet-to-subnet traffic). Kept as its own table rather than
# reusing the public one so a future NAT Gateway only has to change this
# one route table, not every public subnet's.
resource "aws_route_table" "private" {
  vpc_id = aws_vpc.main.id

  tags = {
    Name = "${var.name_prefix}-private-rt"
  }
}

resource "aws_route_table_association" "private" {
  count = var.az_count

  subnet_id      = aws_subnet.private[count.index].id
  route_table_id = aws_route_table.private.id
}

# Every VPC gets one of these whether or not anything uses it. Nothing in
# this project is meant to rely on the default security group (every
# real resource gets its own, purpose-built one in a later module), so
# lock it down to nothing rather than leave AWS's own "allow all
# traffic between members" default sitting there unused but permissive.
resource "aws_default_security_group" "main" {
  vpc_id = aws_vpc.main.id

  tags = {
    Name = "${var.name_prefix}-default-sg-locked-down"
  }
}

resource "aws_cloudwatch_log_group" "flow_logs" {
  # checkov:skip=CKV_AWS_158: CloudWatch Logs already encrypts at rest
  # with an AWS-owned key by default; a customer-managed CMK is extra
  # cost and rotation overhead for traffic metadata that isn't a secret.
  # checkov:skip=CKV_AWS_338: 14 days is deliberate -- this is for
  # debugging connectivity issues, not a compliance audit trail. Short
  # retention keeps the (tiny but nonzero) CloudWatch Logs cost down.
  name              = "/fairfax-ridesharing/${var.name_prefix}/vpc-flow-logs"
  retention_in_days = var.flow_log_retention_days
}

data "aws_iam_policy_document" "flow_logs_assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["vpc-flow-logs.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "flow_logs" {
  name               = "${var.name_prefix}-vpc-flow-logs"
  assume_role_policy = data.aws_iam_policy_document.flow_logs_assume.json
}

data "aws_iam_policy_document" "flow_logs_publish" {
  statement {
    actions = [
      "logs:CreateLogStream",
      "logs:PutLogEvents",
      "logs:DescribeLogGroups",
      "logs:DescribeLogStreams",
    ]
    resources = ["${aws_cloudwatch_log_group.flow_logs.arn}:*"]
  }
}

resource "aws_iam_role_policy" "flow_logs_publish" {
  name   = "${var.name_prefix}-vpc-flow-logs-publish"
  role   = aws_iam_role.flow_logs.id
  policy = data.aws_iam_policy_document.flow_logs_publish.json
}

resource "aws_flow_log" "main" {
  vpc_id               = aws_vpc.main.id
  traffic_type         = "ALL"
  log_destination_type = "cloud-watch-logs"
  log_destination      = aws_cloudwatch_log_group.flow_logs.arn
  iam_role_arn         = aws_iam_role.flow_logs.arn

  tags = {
    Name = "${var.name_prefix}-vpc-flow-log"
  }
}
