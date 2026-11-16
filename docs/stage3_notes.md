# Stage 3 verification

These are the checks recorded at Stage 3. Subsequent fresh-PostgreSQL and
container checks are recorded in [Stage 4 verification](./stage4_notes.md);
the live Bedrock checks below are still pending.

## Automated checks

| Check | Result |
|---|---|
| Backend test suite | Passed: 62 tests |
| Docker Compose configuration | Passed |
| Terraform formatting and validation | Passed |
| PostgreSQL migration SQL generation | Passed |
| Migration applied to a fresh PostgreSQL database | Not run: Docker daemon is unavailable |
| Terraform plan | Not run: `terraform.tfvars` with actual model profile IDs is absent |

## Manual Bedrock checks

| Check | Result |
|---|---|
| Run a diagnosis against a real Bedrock Knowledge Base manual | Not run |
| Confirm cited excerpts and pages against the source manual | Not run |
| Confirm no-manual behavior with a real Bedrock model | Not run |

Complete the manual checks with configured development AWS resources before
treating Bedrock behavior as verified. Do not include credentials or manual
contents in this file.
