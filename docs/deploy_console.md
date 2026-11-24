# Stage 7 console deployment checklist

This is the Track A path: create `dev-` resources in the AWS console, deploy
through SSM, and use CloudFront as the only public application URL. Run commands
from the repository root unless noted. Do not copy secret values into this
repository, shell history, screenshots, or logs.

## Values to collect

| Value | Development value |
|---|---|
| Region | The same AWS region as the development Knowledge Base |
| Account ID | `aws sts get-caller-identity --query Account --output text` |
| Uploads bucket | `dev-cariq-lite-uploads-<account-id>` |
| Knowledge Base | `dev-cariq-lite-kb` |
| App secret | `dev-cariq-lite/app` |
| Log group | `/dev-cariq-lite/app` |
| EC2 role | `dev-cariq-lite-ec2` |
| Security group | `dev-cariq-lite-api` |
| Instance | `dev-cariq-lite-api` |
| Frontend bucket | `dev-cariq-lite-frontend-<account-id>` |
| CloudFront distribution ID and domain | Record after creating the distribution |
| EC2 instance ID and public DNS | Record after launching the instance |

The current workspace could not discover a development Knowledge Base or
uploads bucket with its configured AWS identity. Confirm the account and region
before creating any resources; do not assume Terraform resources are the
`dev-` resources.

## 1. Secret and log group

In Secrets Manager, create the secret `dev-cariq-lite/app` as an “Other type of
secret” JSON object. Generate values locally and paste them only into the
console:

```bash
openssl rand -hex 32  # jwt_secret: 64 hexadecimal characters
openssl rand -hex 16  # db_password: 32 hexadecimal characters
```

The exact JSON shape is:

```json
{"jwt_secret":"<64-hex-characters>","db_password":"<32-hex-characters>"}
```

Create the CloudWatch log group `/dev-cariq-lite/app` with seven-day retention.

## 2. EC2 instance role

Create the EC2-trusted role `dev-cariq-lite-ec2`. Attach the AWS-managed
`AmazonSSMManagedInstanceCore` policy and an inline policy based on
[app-instance-policy.json](../deploy/iam/app-instance-policy.json). Replace its
placeholders with the actual account, region, model profile/base-model IDs,
uploads bucket, Knowledge Base ID, secret ARN/name, and log-group name.

The `bedrock:InvokeModel` foundation-model resources use a region wildcard
because geo inference profiles may route to another region. The remaining
permissions are scoped to the one Knowledge Base, the `manuals/`, `images/`,
and `deploy/` object prefixes, the one secret, and the one log group.

## 3. Network and EC2

In the default VPC, create security group `dev-cariq-lite-api`:

- Inbound: TCP 80 from the managed prefix list
  `com.amazonaws.global.cloudfront.origin-facing` only.
- Outbound: all.
- No SSH rule and no key pair; use Systems Manager Session Manager.

Launch one Amazon Linux 2023 x86_64 `t3.small` instance with:

- The role and security group above, a public IPv4 address, and no key pair.
- IMDSv2 required.
- A 20 GB encrypted `gp3` root volume.
- User data from [user_data.sh](../deploy/user_data.sh), with the values
  `release_s3_uri`, `secret_id`, `log_group`, and `aws_region` filled in.

Wait for the instance to be online in Systems Manager. Use Session Manager to
create `/opt/cariq/app.config` from [app.config.example](../deploy/app.config.example).
Set the real development Knowledge Base/data source IDs, uploads bucket, region,
and enabled Bedrock model IDs. The file is non-secret; keep it root-owned and
mode `0600`.

## 4. Deploy the API

Commit the release first; the release script intentionally archives `HEAD` and
does not upload uncommitted workspace files. On the deployment laptop, set:

```bash
export UPLOADS_BUCKET=dev-cariq-lite-uploads-<account-id>
export INSTANCE_ID=<instance-id>
export AWS_REGION=<knowledge-base-region>
deploy/release.sh
```

The script uploads `git archive HEAD` to the bucket's `deploy/` prefix and
starts the update over SSM. On the first deployment it bootstraps the updater
from that archive. Inspect the SSM command result, then verify the instance
locally through Session Manager:

```bash
curl --fail http://localhost/api/health
```

The health endpoint runs `SELECT 1`; database failure returns 503. The
production compose file does not publish PostgreSQL. Both containers send logs
to the configured CloudWatch group.

## 5. Frontend and CloudFront

Create private bucket `dev-cariq-lite-frontend-<account-id>` with S3 Block
Public Access enabled. Create a CloudFront distribution with:

1. S3 frontend origin using OAC and a bucket policy restricted to this
   distribution.
2. HTTP-only custom origin using the EC2 public DNS, port 80, and a 60-second
   origin response timeout.
3. `/api/*` behaviour to EC2: redirect HTTP to HTTPS, all supported methods
   (`GET`, `HEAD`, `OPTIONS`, `PUT`, `POST`, `PATCH`, `DELETE`),
   `CachingDisabled`, and `AllViewerExceptHostHeader`.
4. Default behaviour to S3: `CachingOptimized` and the SPA rewrite CloudFront
   Function from [cloudfront.tf](../infra/cloudfront.tf).
5. No custom error responses; set default root object to `index.html`.

Set the collected bucket, distribution ID, and region on the laptop, then run:

```bash
export FRONTEND_BUCKET=dev-cariq-lite-frontend-<account-id>
export DISTRIBUTION_ID=<distribution-id>
export AWS_REGION=<knowledge-base-region>
deploy/frontend.sh
```

The script builds with `npm ci`, uploads hashed assets with long cache headers,
uploads `index.html` with `no-cache`, and invalidates `/index.html`.

## 6. Budget and smoke-test record

Create or verify the monthly AWS Budget with email alerts. Record the budget
and resource identifiers in [stage7_notes.md](./stage7_notes.md), not secret
values.

The full smoke-test checklist is in [stage7_notes.md](./stage7_notes.md).
