resource "aws_secretsmanager_secret" "app" {
  name                    = "${var.name_prefix}/app"
  description             = "JSON: jwt_secret, db_password, database_url and langsmith_api_key. Values are set with the CLI, never in Terraform."
  recovery_window_in_days = 0
}
