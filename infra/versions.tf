terraform {
  required_version = ">= 1.6.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 6.27" # S3 Vectors resources
    }
  }

  # Local state (solo project). State files are gitignored.
}

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project   = var.name_prefix
      ManagedBy = "terraform"
      Purpose   = "ai-engineering-course"
    }
  }
}
