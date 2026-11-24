#!/bin/bash
set -euo pipefail

dnf install -y docker awscli curl
systemctl enable --now docker

architecture="$(uname -m)"
case "$architecture" in
    x86_64) compose_architecture=x86_64 ;;
    aarch64) compose_architecture=aarch64 ;;
    *)
        echo "Unsupported instance architecture: $architecture" >&2
        exit 1
        ;;
esac

plugin_dir=/usr/local/lib/docker/cli-plugins
install -d -m 0755 "$plugin_dir"
curl --fail --location --silent --show-error \
    "https://github.com/docker/compose/releases/latest/download/docker-compose-linux-$compose_architecture" \
    --output "$plugin_dir/docker-compose"
chmod 0755 "$plugin_dir/docker-compose"
docker compose version

install -d -m 0755 /opt/cariq
cat > /opt/cariq/deploy.env <<EOF
RELEASE_S3_URI=${release_s3_uri}
SECRET_ID=${secret_id}
LOG_GROUP=${log_group}
AWS_REGION=${aws_region}
EOF
chmod 0600 /opt/cariq/deploy.env
