# infra/ — Terraform for CarIQ Lite

Written one stage at a time alongside the app, **applied only at the end**.
During development, resources are created by hand in the console with a `dev-`
prefix; this stack uses `var.name_prefix` (default `cariq-lite`) so the two
never collide. At the end: `terraform apply` → redeploy → smoke test → delete
the `dev-` console resources.

## Per-stage workflow

```bash
cd infra
cp terraform.tfvars.example terraform.tfvars   # once; fill in your email
terraform init
terraform fmt -check
terraform validate
terraform plan -var-file=terraform.tfvars      # review only — do NOT apply until stage 7
```

## Secrets

Terraform creates Secrets Manager secret *containers* only (stage 7). Values are
set by hand after apply so they never enter Terraform state:

```bash
aws secretsmanager put-secret-value --secret-id <name> --secret-string '<value>'
```

## Cleanup

```bash
terraform destroy -var-file=terraform.tfvars
```

Buckets use `force_destroy = true`, so objects are removed with them. Manually
created resources (anything noted under "Manual steps" below) and the `dev-`
console resources must be deleted by hand. CloudFront takes several minutes to
disable and delete.

## What each stage added

### Stage 1
- AWS provider with `default_tags` (Project, ManagedBy, Purpose).
- `uploads` S3 bucket — manuals (+ `.metadata.json` sidecars for KB filtering)
  and chat images. Public access fully blocked, ACLs disabled, SSE-S3 encryption,
  TLS-only bucket policy, `force_destroy` for clean teardown.
- Monthly AWS Budget with email alerts at 50% / 80% actual and 100% forecast.

### Stage 2
- `aws_s3vectors_vector_bucket` + `aws_s3vectors_index` (1024 dims, cosine) —
  cheapest vector store for a Bedrock KB; chunk text kept non-filterable.
- KB service role: trust limited to this account's knowledge bases; permissions
  scoped to the embedding model ARN, `manuals/*` in the uploads bucket, and the
  vector index. No wildcards.
- Bedrock Knowledge Base (Titan Text Embeddings V2) + S3 data source restricted
  to `manuals/` with fixed-size chunking (400 tokens, 20% overlap; variables so
  the chunking eval in stage 5 can change them). The embedding dimensions and
  S3 Vectors index both explicitly use 1024-dimensional float32 vectors.
- Requires AWS provider >= 6.27 for S3 Vectors. Resource arguments were checked
  against the current AWS provider documentation and `terraform validate`.

### Stage 3
- `aws_iam_policy.app` is standalone and will be attached to the ECS task role in
  stage 7:
  - `bedrock:InvokeModel` on agent, judge, image, and topic-check inference profiles and their
    underlying foundation models in any region (`*` is required because geo
    inference profiles route across regions).
  - KB `Retrieve`, `StartIngestionJob`, `GetIngestionJob`, and
    `GetKnowledgeBaseDocuments` on this knowledge base only.
  - S3 Put/Get/Delete on `manuals/*` and `images/*` only.
- New variables: `agent_model_id`, `judge_model_id`, `image_model_id`, and
  `topic_model_id` inference profile ids.
- Replace the example placeholders with real Bedrock inference profile ids in
  the gitignored `terraform.tfvars` before running `terraform plan`.

### Stage 4
- No new Terraform resources or permissions. Processed chat photos use the
  existing private uploads bucket under `images/`; only `manuals/` is ingested
  into the Knowledge Base.
- Vision calls use `image_model_id` (falling back to the agent model when
  `BEDROCK_IMAGE_MODEL_ID` is unset); the independent safety judge uses
  `judge_model_id`; and the topic check uses `topic_model_id` (falling back to
  the judge model). Configure the corresponding `BEDROCK_*_MODEL_ID` values
  with enabled model profiles. All calls use the Stage 3 app policy.
- Local image, citation, safety, and blocked-response checks are recorded in
  [Stage 4 verification](../docs/stage4_notes.md). Real Bedrock checks remain
  separate; no infrastructure was applied.

### Stage 5
- No infrastructure changes. Evals run locally against the dev KB and Bedrock
  models using your AWS profile.

### Stage 6
- Private frontend bucket readable only by the CloudFront distribution (OAC +
  bucket policy scoped to the distribution ARN).
- One CloudFront distribution: `/api/*` → ALB for the API (caching disabled, all
  methods, viewer headers forwarded, 60 s origin read timeout); everything else
  → S3 frontend.
- SPA routing via a CloudFront Function on the S3 behaviour only, so API 404s
  stay 404s (custom error responses would rewrite them to index.html).
- Same origin for frontend and API → no CORS, HTTPS for free.
- Frontend deploy: `aws s3 sync frontend/dist s3://<bucket> --delete`, upload
  `index.html` with `Cache-Control: no-cache`, then invalidate `/index.html`.

### Stage 7
- Immutable ECR repository for versioned API images, with push scanning and a
  lifecycle rule retaining the latest 20 releases.
- ECS Fargate cluster, 0.5 vCPU / 1 GB API task, execution role for ECR/logs/
  secret injection, and a separate task role with the Stage 3 app permissions.
  The service starts at zero tasks; `deploy/release-ecs.sh` deploys the first
  image and sets the service to one task.
- Application Load Balancer in the default VPC. CloudFront is its only inbound
  source; the ECS task security group accepts port 8000 only from the ALB.
  Tasks use public subnets and public IPs for outbound AWS service access, but
  are not directly reachable through their security group.
- Amazon Linux 2023 EC2 host runs only PostgreSQL 16 in Docker Compose on an
  encrypted 20 GB volume. Port 5432 is allowed only from the ECS task security
  group. Use SSM, not SSH.
- One Secrets Manager container for `jwt_secret`, `db_password`, and the API's
  `database_url`; Terraform never stores secret values. The database host reads
  `db_password` from Secrets Manager, while ECS injects `jwt_secret` and
  `database_url` into the API task.
- CloudWatch log group with seven-day retention for API and database logs.
  Terraform was formatted and validated locally; no resources were applied.
- Optional GitHub Actions deploy role (`iam_github.tf`), created only when
  `github_repository` is set. It uses GitHub OIDC (no stored AWS keys) and
  trusts only `repo:<owner>/<repo>:environment:production`. Its policy allows
  ECR push to the API repository, task-definition register/describe, update/
  describe of the API service, `iam:PassRole` for the two API roles (to ECS
  tasks only), writes to the frontend bucket, and invalidation of this
  distribution. Set `create_github_oidc_provider = false` if the account
  already has the GitHub OIDC provider.

## Continuous deployment (GitHub Actions)

`.github/workflows/deploy.yml` runs on every push to `master` (merged PRs) and
on manual dispatch. It runs backend pytest and frontend lint/test/build, then
deploys with `deploy/release-ecs.sh` and `deploy/frontend.sh`, and smoke-tests
`/api/health`. It never runs evals or Terraform.

The deploy job is skipped until `AWS_DEPLOY_ROLE_ARN` is set. After applying
with `github_repository` set:

1. In GitHub → Settings → Environments, create `production` and restrict
   deployment branches to `master`.
2. Add these repository (or environment) **variables** from Terraform outputs
   — none of them are secrets:

   | Variable | Terraform output |
   |---|---|
   | `AWS_DEPLOY_ROLE_ARN` | `github_deploy_role_arn` |
   | `AWS_REGION` | `region` |
   | `ECR_REPOSITORY_URI` | `ecr_repository_url` |
   | `ECS_CLUSTER` | `ecs_cluster_name` |
   | `ECS_SERVICE` | `ecs_service_name` |
   | `TASK_DEFINITION_FAMILY` | `task_definition_family` |
   | `FRONTEND_BUCKET` | `frontend_bucket_name` |
   | `DISTRIBUTION_ID` | `cloudfront_distribution_id` |
   | `APP_URL` | `app_url` |

3. Make sure the secret has values and PostgreSQL is started (see below)
   before the first deploy; otherwise ECS tasks fail health checks and the
   circuit breaker rolls back.

## Apply from scratch (optional Terraform track)

The demo path uses hand-created `dev-` resources in
[the console checklist](../docs/deploy_console.md). Do not apply this fresh
Terraform stack unless the user explicitly approves it and is ready to replace
the demo path with the `cariq-lite` stack.

After review and explicit approval:

```bash
cd infra
terraform apply -var-file=terraform.tfvars
```

Then set the secret value out of band (never in Terraform variables/state or
shell history). The Secrets Manager JSON must have this shape; generate both
keys locally and set the value through the Secrets Manager console or another
secure input method:

```json
{
  "jwt_secret": "<generated-64-hex>",
  "db_password": "<generated-32-hex>",
  "database_url": "postgresql+asyncpg://cariq:<same-generated-32-hex>@<database-private-ip>:5432/cariq"
}
```

Use the database private IP from `terraform output -raw database_private_ip`.
After setting the secret, start PostgreSQL over SSM with
`sudo systemctl start cariq-postgres` on the database instance.

Export the Terraform outputs and deploy the API image from a committed release:

```bash
export AWS_REGION="$(terraform output -raw region)"
export ECR_REPOSITORY_URI="$(terraform output -raw ecr_repository_url)"
export ECS_CLUSTER="$(terraform output -raw ecs_cluster_name)"
export ECS_SERVICE="$(terraform output -raw ecs_service_name)"
export TASK_DEFINITION_FAMILY="$(terraform output -raw task_definition_family)"
../deploy/release-ecs.sh
```

Then set `FRONTEND_BUCKET` and `DISTRIBUTION_ID` from Terraform outputs and run
[`deploy/frontend.sh`](../deploy/frontend.sh). Finish with
[the Stage 7 smoke tests](../docs/stage7_notes.md).

The ECS service's desired count and task definition are deployment-managed:
Terraform creates the service with zero tasks, then the release script registers
an immutable image tagged with the commit SHA and build timestamp, registers a
task definition for it, and scales the service to one. Re-run the release script
after Terraform task-definition changes so the service uses the latest
configuration.

## Manual steps
- Amazon Titan Text Embeddings V2 does not require a separate model-access
  toggle. Confirm it is available in the selected region and is not blocked by
  account-level policies.
- Anthropic models earlier than Claude Opus 4.7 require the Bedrock Anthropic
  First Time Use (FTU) form before invocation. Complete it once for the AWS
  account (or organization, if managed centrally) in the Bedrock model catalog
  or playground. Models already approved for this account do not need the form
  submitted again.
- On the first invocation of a serverless model served through AWS Marketplace,
  Bedrock may initiate subscription automatically. The identity making that
  first invocation must have the required AWS Marketplace permissions. The
  ECS task role and database EC2 role intentionally do not have subscription
  permissions; complete any required first-use setup with an authorized
  operator before deploying. Do not add Marketplace subscription permissions
  to the runtime roles.
- Confirm each configured model or inference profile is available in the
  selected region and allowed by account policies. The app's runtime IAM policy
  grants invocation only for the configured model IDs.
- The console deployment requires the one-time setup and verification described
  in [the console checklist](../docs/deploy_console.md).
- The Terraform ECS deployment uses PostgreSQL on EC2 rather than RDS to keep
  the learning stack small. Its database host and Fargate tasks use public
  subnets; security groups restrict database access to API tasks and API access
  to the load balancer. A production deployment should use private subnets,
  managed database backups, and a private egress strategy.
- The AWS identity running `release-ecs.sh` needs ECR image push permissions for
  this repository, ECS task-definition registration and service update/read
  permissions, and `iam:PassRole` limited to the API task and execution role
  ARNs. The frontend release identity also needs write access to the frontend
  bucket and permission to invalidate this CloudFront distribution.
