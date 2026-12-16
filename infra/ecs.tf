data "aws_ec2_managed_prefix_list" "cloudfront" {
  name = "com.amazonaws.global.cloudfront.origin-facing"
}

resource "aws_ecr_repository" "api" {
  name                 = "${var.name_prefix}/api"
  image_tag_mutability = "IMMUTABLE"
  force_delete         = true

  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_ecr_lifecycle_policy" "api" {
  repository = aws_ecr_repository.api.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Keep the most recent 20 release images."
      selection = {
        tagStatus     = "tagged"
        tagPrefixList = ["release-"]
        countType     = "imageCountMoreThan"
        countNumber   = 20
      }
      action = {
        type = "expire"
      }
    }]
  })
}

resource "aws_security_group" "api_load_balancer" {
  name        = "${var.name_prefix}-api-alb"
  description = "HTTP from CloudFront origin-facing IPs only."
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description     = "HTTP from CloudFront origin-facing IPs only"
    from_port       = 80
    to_port         = 80
    protocol        = "tcp"
    prefix_list_ids = [data.aws_ec2_managed_prefix_list.cloudfront.id]
  }

  egress {
    description = "Forward API traffic to ECS tasks."
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_security_group" "api_tasks" {
  name        = "${var.name_prefix}-api-tasks"
  description = "Allow API traffic only from the load balancer."
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description     = "API traffic from the load balancer"
    from_port       = 8000
    to_port         = 8000
    protocol        = "tcp"
    security_groups = [aws_security_group.api_load_balancer.id]
  }

  egress {
    description = "Outbound to AWS APIs, ECR, and external services."
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_lb" "api" {
  name               = "${var.name_prefix}-api-alb"
  internal           = false
  load_balancer_type = "application"
  security_groups    = [aws_security_group.api_load_balancer.id]
  subnets            = data.aws_subnets.default.ids

  lifecycle {
    precondition {
      condition     = length(data.aws_subnets.default.ids) >= 2
      error_message = "The Application Load Balancer requires default subnets in at least two Availability Zones."
    }
  }
}

resource "aws_lb_target_group" "api" {
  name        = "${var.name_prefix}-api-tg"
  port        = 8000
  protocol    = "HTTP"
  target_type = "ip"
  vpc_id      = data.aws_vpc.default.id

  health_check {
    enabled             = true
    path                = "/api/health"
    protocol            = "HTTP"
    matcher             = "200-299"
    interval            = 30
    timeout             = 5
    healthy_threshold   = 2
    unhealthy_threshold = 3
  }
}

resource "aws_lb_listener" "api" {
  load_balancer_arn = aws_lb.api.arn
  port              = 80
  protocol          = "HTTP"

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.api.arn
  }
}

resource "aws_ecs_cluster" "api" {
  name = "${var.name_prefix}-api"
}

data "aws_iam_policy_document" "ecs_task_trust" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "api_execution" {
  name               = "${var.name_prefix}-api-execution"
  assume_role_policy = data.aws_iam_policy_document.ecs_task_trust.json
}

resource "aws_iam_role_policy_attachment" "api_execution" {
  role       = aws_iam_role.api_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

data "aws_iam_policy_document" "api_execution_secrets" {
  statement {
    sid       = "ReadApiSecrets"
    effect    = "Allow"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [aws_secretsmanager_secret.app.arn]
  }
}

resource "aws_iam_role_policy" "api_execution_secrets" {
  name   = "${var.name_prefix}-api-execution-secrets"
  role   = aws_iam_role.api_execution.id
  policy = data.aws_iam_policy_document.api_execution_secrets.json
}

resource "aws_iam_role" "api_task" {
  name               = "${var.name_prefix}-api-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_task_trust.json
}

resource "aws_iam_role_policy_attachment" "api_task" {
  role       = aws_iam_role.api_task.name
  policy_arn = aws_iam_policy.app.arn
}

resource "aws_ecs_task_definition" "api" {
  family                   = "${var.name_prefix}-api"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = "512"
  memory                   = "1024"
  execution_role_arn       = aws_iam_role.api_execution.arn
  task_role_arn            = aws_iam_role.api_task.arn

  container_definitions = jsonencode([
    {
      name      = "api"
      image     = "${aws_ecr_repository.api.repository_url}:bootstrap"
      essential = true
      portMappings = [{
        containerPort = 8000
        hostPort      = 8000
        protocol      = "tcp"
      }]
      environment = concat([
        { name = "AWS_REGION", value = var.region },
        { name = "S3_UPLOADS_BUCKET", value = aws_s3_bucket.uploads.bucket },
        { name = "KB_ID", value = aws_bedrockagent_knowledge_base.manuals.id },
        { name = "KB_DATA_SOURCE_ID", value = aws_bedrockagent_data_source.manuals.data_source_id },
        { name = "BEDROCK_AGENT_MODEL_ID", value = var.agent_model_id },
        { name = "BEDROCK_JUDGE_MODEL_ID", value = var.judge_model_id },
        { name = "BEDROCK_IMAGE_MODEL_ID", value = var.image_model_id },
        { name = "BEDROCK_TOPIC_MODEL_ID", value = var.topic_model_id },
        { name = "RETRIEVAL_MIN_SCORE", value = "0.4" },
        { name = "DIAGNOSIS_PROMPT_VERSION", value = "v1" },
        { name = "RERANK_ENABLED", value = tostring(var.rerank_enabled) },
        { name = "RERANK_MODEL_ID", value = var.rerank_model_id },
        { name = "RERANK_REGION", value = local.rerank_region },
        { name = "RECONCILE_ENABLED", value = "true" },
        { name = "RECONCILE_INTERVAL_SECONDS", value = "60" },
        { name = "LANGSMITH_TRACING", value = tostring(var.langsmith_tracing) },
        ], var.langsmith_tracing ? [
        { name = "LANGSMITH_PROJECT", value = var.langsmith_project },
        { name = "LANGSMITH_ENDPOINT", value = var.langsmith_endpoint },
      ] : [])
      secrets = concat([
        {
          name      = "DATABASE_URL"
          valueFrom = "${aws_secretsmanager_secret.app.arn}:database_url::"
        },
        {
          name      = "JWT_SECRET"
          valueFrom = "${aws_secretsmanager_secret.app.arn}:jwt_secret::"
        },
        ], var.langsmith_tracing ? [
        {
          # ECS fails the task at start if this JSON field is missing, so add it to the secret first.
          name      = "LANGSMITH_API_KEY"
          valueFrom = "${aws_secretsmanager_secret.app.arn}:langsmith_api_key::"
        },
      ] : [])
      healthCheck = {
        command = [
          "CMD-SHELL",
          "python -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)\"",
        ]
        interval    = 30
        timeout     = 5
        retries     = 3
        startPeriod = 90
      }
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.app.name
          "awslogs-region"        = var.region
          "awslogs-stream-prefix" = "api"
        }
      }
    }
  ])
}

resource "aws_ecs_service" "api" {
  name             = "${var.name_prefix}-api"
  cluster          = aws_ecs_cluster.api.arn
  task_definition  = aws_ecs_task_definition.api.arn
  desired_count    = 0
  launch_type      = "FARGATE"
  platform_version = "LATEST"

  deployment_minimum_healthy_percent = 0
  deployment_maximum_percent         = 100
  health_check_grace_period_seconds  = 120

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets          = data.aws_subnets.default.ids
    security_groups  = [aws_security_group.api_tasks.id]
    assign_public_ip = true
  }

  load_balancer {
    target_group_arn = aws_lb_target_group.api.arn
    container_name   = "api"
    container_port   = 8000
  }

  lifecycle {
    ignore_changes = [
      desired_count,
      task_definition,
    ]
  }

  depends_on = [aws_lb_listener.api]
}
