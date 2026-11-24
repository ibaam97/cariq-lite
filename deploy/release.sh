#!/bin/bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
: "${UPLOADS_BUCKET:?Set UPLOADS_BUCKET to the private uploads bucket name}"
: "${INSTANCE_ID:?Set INSTANCE_ID to the EC2 instance ID}"
: "${AWS_REGION:?Set AWS_REGION to the deployment region}"
if [[ ! "$UPLOADS_BUCKET" =~ ^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$ ]]; then
    echo "UPLOADS_BUCKET is not a valid S3 bucket name." >&2
    exit 1
fi
if [[ ! "$AWS_REGION" =~ ^[a-z0-9-]+$ ]]; then
    echo "AWS_REGION is invalid." >&2
    exit 1
fi

archive="$(mktemp "${TMPDIR:-/tmp}/cariq-release.XXXXXX.tar.gz")"
trap 'rm -f -- "$archive"' EXIT

git -C "$repo_root" archive --format=tar.gz --output "$archive" HEAD
aws s3 cp "$archive" "s3://$UPLOADS_BUCKET/deploy/release.tar.gz" \
    --region "$AWS_REGION"
bootstrap_command="if [ -x /opt/cariq/app/deploy/update.sh ]; then /opt/cariq/app/deploy/update.sh; else install -d -m 0700 /opt/cariq/bootstrap && aws s3 cp s3://$UPLOADS_BUCKET/deploy/release.tar.gz /opt/cariq/bootstrap/release.tar.gz --region $AWS_REGION && tar --no-same-owner --no-same-permissions -xzf /opt/cariq/bootstrap/release.tar.gz -C /opt/cariq/bootstrap && bash /opt/cariq/bootstrap/deploy/update.sh && rm -rf /opt/cariq/bootstrap; fi"
parameters="$(
    COMMAND="$bootstrap_command" python3 -c \
        'import json, os; print(json.dumps({"commands": [os.environ["COMMAND"]]}))'
)"
command_id="$(
    aws ssm send-command \
        --instance-ids "$INSTANCE_ID" \
        --document-name AWS-RunShellScript \
        --parameters "$parameters" \
        --comment "Deploy CarIQ Lite release" \
        --region "$AWS_REGION" \
        --query 'Command.CommandId' \
        --output text
)"
printf 'SSM command id: %s\n' "$command_id"
