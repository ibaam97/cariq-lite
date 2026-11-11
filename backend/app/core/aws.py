import os

import boto3

from app.core.config import get_settings

settings = get_settings()
if not settings.aws_profile:
    # Compose can pass an empty AWS_PROFILE, which boto3 treats as a profile name.
    os.environ.pop("AWS_PROFILE", None)

aws_session = boto3.Session(
    profile_name=settings.aws_profile or None,
    region_name=settings.aws_region,
)
