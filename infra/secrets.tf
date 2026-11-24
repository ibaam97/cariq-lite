resource "aws_secretsmanager_secret" "app" {
  name                    = "${var.name_prefix}/app"
  description             = "JSON: jwt_secret and db_password. Value is set separately, never in Terraform."
  recovery_window_in_days = 0
}
