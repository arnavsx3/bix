# One region's network: a VPC across two AZs with public, app and database
# subnets, and a single NAT gateway (ADR 0006).
#
# If create_fault_acl is true, a deny-all network ACL is also created with no
# subnets. The game-day script moves every subnet onto it to cut the region
# off (ADR 0002).

terraform {
  required_version = ">= 1.11"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.75"
    }
  }
}

locals {
  # /16 split into /20s: public 0-1, app 2-3, db 4-5.
  public_cidrs = [for i in range(2) : cidrsubnet(var.cidr, 4, i)]
  app_cidrs    = [for i in range(2) : cidrsubnet(var.cidr, 4, i + 2)]
  db_cidrs     = [for i in range(2) : cidrsubnet(var.cidr, 4, i + 4)]
}

resource "aws_vpc" "this" {
  cidr_block           = var.cidr
  enable_dns_support   = true
  enable_dns_hostnames = true

  tags = { Name = var.name }
}

# The default security group allows all traffic between its members. Nothing
# uses it, so it is emptied.
resource "aws_default_security_group" "this" {
  vpc_id = aws_vpc.this.id
  tags   = { Name = "${var.name}-default-unused" }
}

resource "aws_internet_gateway" "this" {
  vpc_id = aws_vpc.this.id
  tags   = { Name = var.name }
}

resource "aws_subnet" "public" {
  count             = 2
  vpc_id            = aws_vpc.this.id
  cidr_block        = local.public_cidrs[count.index]
  availability_zone = var.azs[count.index]
  tags              = { Name = "${var.name}-public-${var.azs[count.index]}", tier = "public" }

  # Destroy subnets before the fault ACL. A drill leaves subnets associated
  # with it, and an ACL with associations cannot be deleted.
  depends_on = [aws_network_acl.fault]
}

resource "aws_subnet" "app" {
  count             = 2
  vpc_id            = aws_vpc.this.id
  cidr_block        = local.app_cidrs[count.index]
  availability_zone = var.azs[count.index]
  tags              = { Name = "${var.name}-app-${var.azs[count.index]}", tier = "app" }

  depends_on = [aws_network_acl.fault]
}

resource "aws_subnet" "db" {
  count             = 2
  vpc_id            = aws_vpc.this.id
  cidr_block        = local.db_cidrs[count.index]
  availability_zone = var.azs[count.index]
  tags              = { Name = "${var.name}-db-${var.azs[count.index]}", tier = "db" }

  depends_on = [aws_network_acl.fault]
}

resource "aws_eip" "nat" {
  domain = "vpc"
  tags   = { Name = "${var.name}-nat" }
}

resource "aws_nat_gateway" "this" {
  allocation_id = aws_eip.nat.id
  subnet_id     = aws_subnet.public[0].id
  tags          = { Name = var.name }

  depends_on = [aws_internet_gateway.this]
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.this.id
  tags   = { Name = "${var.name}-public" }
}

resource "aws_route" "public_internet" {
  route_table_id         = aws_route_table.public.id
  destination_cidr_block = "0.0.0.0/0"
  gateway_id             = aws_internet_gateway.this.id
}

resource "aws_route_table_association" "public" {
  count          = 2
  subnet_id      = aws_subnet.public[count.index].id
  route_table_id = aws_route_table.public.id
}

resource "aws_route_table" "private" {
  vpc_id = aws_vpc.this.id
  tags   = { Name = "${var.name}-private" }
}

resource "aws_route" "private_nat" {
  route_table_id         = aws_route_table.private.id
  destination_cidr_block = "0.0.0.0/0"
  nat_gateway_id         = aws_nat_gateway.this.id
}

resource "aws_route_table_association" "app" {
  count          = 2
  subnet_id      = aws_subnet.app[count.index].id
  route_table_id = aws_route_table.private.id
}

# Database subnets have no route out of the VPC.
resource "aws_route_table" "db" {
  vpc_id = aws_vpc.this.id
  tags   = { Name = "${var.name}-db" }
}

resource "aws_route_table_association" "db" {
  count          = 2
  subnet_id      = aws_subnet.db[count.index].id
  route_table_id = aws_route_table.db.id
}

# A network ACL with no rules denies everything, both ways.
resource "aws_network_acl" "fault" {
  count  = var.create_fault_acl ? 1 : 0
  vpc_id = aws_vpc.this.id
  tags   = { Name = "${var.name}-fault-deny-all", purpose = "fault-injection" }

  # The game-day script associates subnets with this ACL outside Terraform.
  lifecycle {
    ignore_changes = [subnet_ids]
  }
}
