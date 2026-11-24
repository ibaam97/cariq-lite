# Stage 7 deployment verification

## Deployment status

The production runtime, deployment scripts, and Terraform configuration are
implemented locally. No AWS resources were created or changed from this
workspace. The configured AWS identity could not list Bedrock Knowledge Bases,
and the expected development uploads bucket was not present in the accessible
account. The console deployment and its acceptance checks remain pending.

Do not record secret values, JWTs, request bodies, full manual text, or
credentials here. Fill in the identifiers and results after completing the
[console deployment checklist](./deploy_console.md).

| Item | Value / result |
|---|---|
| Region | Pending |
| Development Knowledge Base ID | Pending |
| Uploads bucket | `dev-cariq-lite-uploads-<account-id>` |
| Frontend bucket | `dev-cariq-lite-frontend-<account-id>` |
| EC2 instance ID / public DNS | Pending |
| CloudFront distribution ID / URL | Pending |
| Budget screenshot captured | Pending |
| CloudWatch log group screenshot captured | Pending |

## Smoke tests

| Check | Expected | Result |
|---|---|---|
| `https://<cloudfront-domain>/api/health` | 200 and `{"status":"ok"}` | Not run |
| `http://<ec2-public-dns>/api/health` from laptop | Times out (CloudFront-only ingress) | Not run |
| Reload `https://<cloudfront-domain>/cars` | Frontend loads through SPA rewrite | Not run |
| `GET /api/cars/<random-uuid>` with a valid token | 404 JSON, not `index.html` | Not run |
| Register, add car, upload manual, poll to ready | Successful | Not run |
| Chat with photo and receive diagnosis | Successful, sources and review state visible | Not run |
| 30–50 second request | Completes without CloudFront 504 | Not run |
| CloudWatch `api` and `db` streams | Request lines present; no credentials or user content | Not run |

Record a brief result, timestamp, and relevant resource identifier for each
check. Do not paste logs containing request bodies or secret values.

## Separate Terraform ECS track

The Terraform stack uses an ALB and ECS Fargate for the API, with PostgreSQL on
a separate EC2 host. It is not the `dev-` console deployment above. Do not apply
Terraform without explicit approval. After an approved apply, set the three-key
Secrets Manager value, start PostgreSQL through SSM, deploy with
[`deploy/release-ecs.sh`](../deploy/release-ecs.sh), then deploy the frontend.

| Check | Expected | Result |
|---|---|---|
| ECS service | One running Fargate task using an immutable `release-<commit-sha>-<timestamp>` image | Not run |
| Target group health | API task healthy on `/api/health` | Not run |
| CloudFront `/api/health` | 200 and `{"status":"ok"}` | Not run |
| Direct ALB URL from laptop | Times out (CloudFront-only ingress) | Not run |
| Database access | API task connects; port 5432 is not reachable outside its security group | Not run |
| ECS and database CloudWatch streams | Logs present; no credentials or user content | Not run |

Record resource identifiers and results without secret values or sensitive logs.
