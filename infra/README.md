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
- `aws_iam_policy.app` is standalone and will be attached to the EC2 role in
  stage 7:
  - `bedrock:InvokeModel` on agent and judge inference profiles and their
    underlying foundation models in any region (`*` is required because geo
    inference profiles route across regions).
  - KB `Retrieve`, `StartIngestionJob`, `GetIngestionJob`, and
    `GetKnowledgeBaseDocuments` on this knowledge base only.
  - S3 Put/Get/Delete on `manuals/*` and `images/*` only.
- New variables: `agent_model_id` and `judge_model_id` inference profile ids.
- Replace the example placeholders with real Bedrock inference profile ids in
  the gitignored `terraform.tfvars` before running `terraform plan`.

### Stage 4
- No new Terraform resources or permissions. Processed chat photos use the
  existing private uploads bucket under `images/`; only `manuals/` is ingested
  into the Knowledge Base.
- Vision calls use `agent_model_id`; the independent safety judge uses
  `judge_model_id`. Configure `BEDROCK_AGENT_MODEL_ID` and
  `BEDROCK_JUDGE_MODEL_ID` for the API with the corresponding enabled model
  profiles. Both calls use the Stage 3 app policy.
- Local image, citation, safety, and blocked-response checks are recorded in
  [Stage 4 verification](../docs/stage4_notes.md). Real Bedrock checks remain
  separate; no infrastructure was applied.

## Manual steps
- Enable model access for Titan Text Embeddings V2 (and later the Claude models)
  in the Bedrock console — not manageable in Terraform.
