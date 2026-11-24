#!/bin/bash
set -euo pipefail

dnf install -y docker awscli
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

install -d -m 0700 /opt/cariq/db
cat > /opt/cariq/db/docker-compose.yml <<'COMPOSE'
${db_compose}
COMPOSE

cat > /usr/local/bin/start-cariq-db <<'SCRIPT'
#!/bin/bash
set -euo pipefail
umask 077
secret_file="$(mktemp /run/cariq-db-secret.XXXXXX)"
trap 'rm -f -- "$secret_file"' EXIT

aws secretsmanager get-secret-value \
    --secret-id "${secret_id}" \
    --region "${aws_region}" \
    --query SecretString \
    --output text > "$secret_file"

AWS_REGION="${aws_region}" LOG_GROUP="${log_group}" \
    python3 - "$secret_file" <<'PY'
import json
import os
import re
import sys

with open(sys.argv[1], encoding="utf-8") as secret_file:
    secret = json.load(secret_file)
password = secret.get("db_password")
if not isinstance(password, str) or re.fullmatch(r"[a-fA-F0-9]{32}", password) is None:
    raise SystemExit("App secret db_password must be 32 hexadecimal characters.")

environment = (
    "POSTGRES_PASSWORD=" + password + "\n"
    + "AWS_REGION=" + os.environ["AWS_REGION"] + "\n"
    + "LOG_GROUP=" + os.environ["LOG_GROUP"] + "\n"
)
fd = os.open(
    "/opt/cariq/db/.env",
    os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
    0o600,
)
with os.fdopen(fd, "w", encoding="utf-8") as env_file:
    env_file.write(environment)
PY

exec docker compose \
    --env-file /opt/cariq/db/.env \
    --file /opt/cariq/db/docker-compose.yml \
    up --detach
SCRIPT
chmod 0750 /usr/local/bin/start-cariq-db

cat > /etc/systemd/system/cariq-postgres.service <<'UNIT'
[Unit]
Description=CarIQ Lite PostgreSQL container
After=docker.service network-online.target
Requires=docker.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/bin/start-cariq-db
ExecStop=/usr/bin/docker compose --env-file /opt/cariq/db/.env --file /opt/cariq/db/docker-compose.yml down
TimeoutStartSec=0

[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable cariq-postgres
