terraform {
  required_version = ">= 1.10.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.80"
    }
  }
}

resource "aws_vpc" "main" {
  cidr_block           = var.vpc_cidr
  enable_dns_support   = true
  enable_dns_hostnames = true

  tags = {
    Name = "${var.name_prefix}-vpc"
  }
}

resource "aws_subnet" "private" {
  count             = length(var.availability_zones)
  vpc_id            = aws_vpc.main.id
  cidr_block        = cidrsubnet(var.vpc_cidr, 4, count.index)
  availability_zone = var.availability_zones[count.index]

  tags = {
    Name = "${var.name_prefix}-private-${var.availability_zones[count.index]}"
  }
}

resource "aws_route_table" "private" {
  vpc_id = aws_vpc.main.id

  tags = {
    Name = "${var.name_prefix}-private-rt"
  }
}

resource "aws_route_table_association" "private" {
  count          = length(aws_subnet.private)
  subnet_id      = aws_subnet.private[count.index].id
  route_table_id = aws_route_table.private.id
}

resource "aws_security_group" "vpce" {
  name        = "${var.name_prefix}-vpce-sg"
  description = "Allow HTTPS from isolated Fargate runner tasks to AWS VPC endpoints"
  vpc_id      = aws_vpc.main.id

  tags = {
    Name = "${var.name_prefix}-vpce-sg"
  }
}

resource "aws_security_group" "runner" {
  name        = "${var.name_prefix}-runner-sg"
  description = "Isolated Fargate runner: no ingress, HTTPS egress only to S3 and VPC endpoints"
  vpc_id      = aws_vpc.main.id

  tags = {
    Name = "${var.name_prefix}-runner-sg"
  }
}

resource "aws_vpc_security_group_ingress_rule" "vpce_from_runner" {
  security_group_id            = aws_security_group.vpce.id
  referenced_security_group_id = aws_security_group.runner.id
  from_port                    = 443
  to_port                      = 443
  ip_protocol                  = "tcp"
  description                  = "HTTPS from runner tasks"
}

resource "aws_vpc_security_group_egress_rule" "runner_to_vpce" {
  security_group_id            = aws_security_group.runner.id
  referenced_security_group_id = aws_security_group.vpce.id
  from_port                    = 443
  to_port                      = 443
  ip_protocol                  = "tcp"
  description                  = "HTTPS to ECR and CloudWatch Logs interface endpoints"
}

resource "aws_vpc_endpoint" "s3" {
  vpc_id            = aws_vpc.main.id
  service_name      = "com.amazonaws.${var.aws_region}.s3"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = [aws_route_table.private.id]

  # The VPC has no NAT or internet gateway, so this endpoint is the runner's only path to S3.
  # Untrusted code can therefore reach only the runner's own job objects and ECR image layers;
  # any other bucket or key (including attacker-owned buckets) is implicitly denied.
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "RunnerJobInput"
        Effect    = "Allow"
        Principal = "*"
        Action    = "s3:GetObject"
        Resource  = "${var.artifacts_bucket_arn}/jobs/*/input.zip"
      },
      {
        Sid       = "RunnerJobResult"
        Effect    = "Allow"
        Principal = "*"
        Action    = "s3:PutObject"
        Resource  = "${var.artifacts_bucket_arn}/jobs/*/results.json"
      },
      {
        Sid       = "EcrImageLayers"
        Effect    = "Allow"
        Principal = "*"
        Action    = "s3:GetObject"
        Resource  = "arn:aws:s3:::prod-${var.aws_region}-starport-layer-bucket/*"
      }
    ]
  })

  tags = {
    Name = "${var.name_prefix}-s3-gateway"
  }
}

resource "aws_vpc_security_group_egress_rule" "runner_to_s3" {
  security_group_id = aws_security_group.runner.id
  prefix_list_id    = aws_vpc_endpoint.s3.prefix_list_id
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
  description       = "HTTPS to S3 Gateway Endpoint (endpoint policy limits it to job objects and ECR layers)"
}

locals {
  endpoint_subnet_ids = var.single_az_endpoints ? [aws_subnet.private[0].id] : aws_subnet.private[*].id
  interface_services  = toset(["ecr.api", "ecr.dkr", "logs"])
}

resource "aws_vpc_endpoint" "interface" {
  for_each = var.enable_vpc_endpoints ? local.interface_services : toset([])

  vpc_id              = aws_vpc.main.id
  service_name        = "com.amazonaws.${var.aws_region}.${each.value}"
  vpc_endpoint_type   = "Interface"
  subnet_ids          = local.endpoint_subnet_ids
  security_group_ids  = [aws_security_group.vpce.id]
  private_dns_enabled = true

  tags = {
    Name = "${var.name_prefix}-${replace(each.value, ".", "-")}-vpce"
  }
}
