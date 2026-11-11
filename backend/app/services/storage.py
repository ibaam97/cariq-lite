from app.core.aws import aws_session

s3_client = aws_session.client("s3")


def put_object(bucket: str, key: str, body: bytes, content_type: str) -> None:
    s3_client.put_object(
        Bucket=bucket,
        Key=key,
        Body=body,
        ContentType=content_type,
    )


def delete_object(bucket: str, key: str) -> None:
    s3_client.delete_object(Bucket=bucket, Key=key)
