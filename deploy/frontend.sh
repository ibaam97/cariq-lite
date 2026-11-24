#!/bin/bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
: "${FRONTEND_BUCKET:?Set FRONTEND_BUCKET to the private frontend bucket name}"
: "${DISTRIBUTION_ID:?Set DISTRIBUTION_ID to the CloudFront distribution id}"
: "${AWS_REGION:?Set AWS_REGION to the deployment region}"

cd "$repo_root/frontend"
npm ci
npm run build

aws s3 sync dist/ "s3://$FRONTEND_BUCKET/" \
    --delete \
    --exclude index.html \
    --cache-control 'public,max-age=31536000,immutable' \
    --region "$AWS_REGION"
aws s3 cp dist/index.html "s3://$FRONTEND_BUCKET/index.html" \
    --cache-control 'no-cache,no-store,must-revalidate' \
    --content-type 'text/html; charset=utf-8' \
    --region "$AWS_REGION"
aws cloudfront create-invalidation \
    --distribution-id "$DISTRIBUTION_ID" \
    --paths /index.html \
    --query 'Invalidation.Id' \
    --output text
