data "aws_vpc" "default" {
  default = true
}

data "aws_subnets" "default" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }

  filter {
    name   = "default-for-az"
    values = ["true"]
  }
}

data "aws_ssm_parameter" "al2023_ami" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}

resource "aws_security_group" "database" {
  name        = "${var.name_prefix}-database"
  description = "PostgreSQL only from the ECS API tasks; use SSM, not SSH."
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description     = "PostgreSQL from ECS API tasks"
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = [aws_security_group.api_tasks.id]
  }

  egress {
    description = "Outbound to AWS APIs and package repositories."
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

data "aws_iam_policy_document" "database_trust" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "database" {
  name               = "${var.name_prefix}-database-ec2"
  assume_role_policy = data.aws_iam_policy_document.database_trust.json
}

resource "aws_iam_role_policy_attachment" "database_ssm" {
  role       = aws_iam_role.database.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

data "aws_iam_policy_document" "database_runtime" {
  statement {
    sid       = "ReadDatabasePassword"
    effect    = "Allow"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [aws_secretsmanager_secret.app.arn]
  }

  statement {
    sid    = "WriteDatabaseLogs"
    effect = "Allow"
    actions = [
      "logs:CreateLogStream",
      "logs:PutLogEvents",
      "logs:DescribeLogStreams",
    ]
    resources = ["${aws_cloudwatch_log_group.app.arn}:*"]
  }
}

resource "aws_iam_role_policy" "database_runtime" {
  name   = "${var.name_prefix}-database-runtime"
  role   = aws_iam_role.database.id
  policy = data.aws_iam_policy_document.database_runtime.json
}

resource "aws_iam_instance_profile" "database" {
  name = "${var.name_prefix}-database-ec2"
  role = aws_iam_role.database.name
}

resource "aws_instance" "database" {
  ami                         = data.aws_ssm_parameter.al2023_ami.value
  instance_type               = var.instance_type
  subnet_id                   = sort(data.aws_subnets.default.ids)[0]
  associate_public_ip_address = true
  iam_instance_profile        = aws_iam_instance_profile.database.name
  vpc_security_group_ids      = [aws_security_group.database.id]

  metadata_options {
    http_tokens   = "required"
    http_endpoint = "enabled"
  }

  root_block_device {
    volume_type = "gp3"
    volume_size = 20
    encrypted   = true
  }

  user_data = templatefile("${path.module}/../deploy/db_user_data.sh", {
    secret_id  = aws_secretsmanager_secret.app.name
    log_group  = aws_cloudwatch_log_group.app.name
    aws_region = var.region
    db_compose = file("${path.module}/../deploy/db-compose.yml")
  })
  user_data_replace_on_change = true

  tags = {
    Name = "${var.name_prefix}-database"
  }

  # The AMI parameter tracks the latest AL2023 release; replacing this host
  # would destroy the Postgres data, so new AMIs apply only to fresh stacks.
  lifecycle {
    ignore_changes = [ami]
  }
}
