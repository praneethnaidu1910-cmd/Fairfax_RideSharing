output "vpc_id" {
  value = aws_vpc.main.id
}

output "vpc_cidr_block" {
  value = aws_vpc.main.cidr_block
}

output "public_subnet_ids" {
  description = "For the ALB and the Fargate services (api/matcher/web) -- see module README note in docs/ARCHITECTURE.md's Phase 5 section for why there's no NAT Gateway."
  value       = aws_subnet.public[*].id
}

output "private_subnet_ids" {
  description = "For RDS only."
  value       = aws_subnet.private[*].id
}
