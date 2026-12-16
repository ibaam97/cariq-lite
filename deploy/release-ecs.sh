#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
: "${AWS_REGION:?Set AWS_REGION to the Terraform stack region}"
: "${ECR_REPOSITORY_URI:?Set ECR_REPOSITORY_URI from Terraform output}"
: "${ECS_CLUSTER:?Set ECS_CLUSTER from Terraform output}"
: "${ECS_SERVICE:?Set ECS_SERVICE from Terraform output}"
: "${TASK_DEFINITION_FAMILY:?Set TASK_DEFINITION_FAMILY from Terraform output}"

commit_sha="$(git -C "$repo_root" rev-parse --verify HEAD)"
image_tag="release-${commit_sha}-$(date -u +%Y%m%dT%H%M%SZ)"
image_uri="${ECR_REPOSITORY_URI}:${image_tag}"
registry="${ECR_REPOSITORY_URI%%/*}"
build_context="$(mktemp -d "${TMPDIR:-/tmp}/cariq-ecs-build.XXXXXX")"
task_definition="$(mktemp "${TMPDIR:-/tmp}/cariq-task.XXXXXX.json")"
registration_input="$(mktemp "${TMPDIR:-/tmp}/cariq-task-registration.XXXXXX.json")"
trap 'rm -rf -- "$build_context"; rm -f -- "$task_definition" "$registration_input"' EXIT

git -C "$repo_root" archive --format=tar HEAD | tar -xf - -C "$build_context"

aws ecr get-login-password --region "$AWS_REGION" |
    docker login --username AWS --password-stdin "$registry"

docker build \
    --platform linux/amd64 \
    --file "$build_context/backend/Dockerfile" \
    --tag "$image_uri" \
    "$build_context"
docker push "$image_uri"

aws ecs describe-task-definition \
    --task-definition "$TASK_DEFINITION_FAMILY" \
    --region "$AWS_REGION" \
    --query taskDefinition \
    --output json > "$task_definition"

python3 - "$task_definition" "$registration_input" "$image_uri" <<'PY'
import json
import sys
from pathlib import Path

source = Path(sys.argv[1])
destination = Path(sys.argv[2])
image_uri = sys.argv[3]
task_definition = json.loads(source.read_text(encoding="utf-8"))
for field in (
    "taskDefinitionArn",
    "revision",
    "status",
    "requiresAttributes",
    "compatibilities",
    "registeredAt",
    "registeredBy",
):
    task_definition.pop(field, None)

api_containers = [
    container
    for container in task_definition["containerDefinitions"]
    if container["name"] == "api"
]
if len(api_containers) != 1:
    raise SystemExit("Expected exactly one API container in the task definition.")
api_containers[0]["image"] = str(image_uri)
Path(destination).write_text(json.dumps(task_definition), encoding="utf-8")
PY

task_revision="$(
    aws ecs register-task-definition \
        --cli-input-json "file://${registration_input}" \
        --region "$AWS_REGION" \
        --query 'taskDefinition.revision' \
        --output text
)"
aws ecs update-service \
    --cluster "$ECS_CLUSTER" \
    --service "$ECS_SERVICE" \
    --task-definition "${TASK_DEFINITION_FAMILY}:${task_revision}" \
    --desired-count 1 \
    --region "$AWS_REGION" \
    --query 'service.serviceName' \
    --output text
# The CLI waiter is capped at 10 minutes; this rollout (health-check start
# period plus ALB deregistration) can take longer. Poll the deployment state
# instead and fail fast if the circuit breaker rolls back.
deadline=$(( $(date +%s) + 20 * 60 ))
while :; do
    read -r rollout_state primary_revision <<<"$(
        aws ecs describe-services \
            --cluster "$ECS_CLUSTER" \
            --services "$ECS_SERVICE" \
            --region "$AWS_REGION" \
            --query 'services[0].deployments[?status==`PRIMARY`] | [0].[rolloutState, taskDefinition]' \
            --output text
    )"
    primary_revision="${primary_revision##*:}"
    case "$rollout_state" in
        COMPLETED)
            if [[ "$primary_revision" == "$task_revision" ]]; then
                break
            fi
            echo "Service settled on revision $primary_revision, not $task_revision." >&2
            exit 1
            ;;
        FAILED)
            echo "ECS deployment of revision $task_revision failed and was rolled back." >&2
            exit 1
            ;;
    esac
    if (( $(date +%s) >= deadline )); then
        echo "ECS deployment did not stabilise within 20 minutes (state: $rollout_state)." >&2
        exit 1
    fi
    sleep 20
done

printf 'Deployed image %s as task definition revision %s.\n' "$image_uri" "$task_revision"
