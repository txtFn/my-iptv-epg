"""Private R2 object storage adapter."""

import hashlib
import os

from urllib.parse import urlsplit


class R2Storage:

    def __init__(self):
        import boto3
        from botocore.config import Config

        endpoint = os.environ["R2_ENDPOINT_URL"]
        self.bucket = os.environ["R2_BUCKET_NAME"]

        parsed = urlsplit(endpoint)

        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or not parsed.hostname.endswith(
                ".r2.cloudflarestorage.com"
            )
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or parsed.port not in (None, 443)
            or parsed.path not in ("", "/")
        ):
            raise ValueError("Invalid private R2 endpoint")

        if self.bucket != "epg-v2-storage":
            raise ValueError("Unexpected storage bucket")

        self.client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=os.environ[
                "R2_ACCESS_KEY_ID"
            ],
            aws_secret_access_key=os.environ[
                "R2_SECRET_ACCESS_KEY"
            ],
            region_name="auto",
            config=Config(
                signature_version="s3v4",
                connect_timeout=10,
                read_timeout=30,
                retries={
                    "total_max_attempts": 2,
                    "mode": "standard"
                },
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
                s3={"addressing_style": "path"}
            )
        )

    def put_new(self, key, data, max_bytes):
        if len(data) > max_bytes:
            raise ValueError("Upload size limit exceeded")

        self.client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=data,
            IfNoneMatch="*",
            Metadata={
                "sha256": hashlib.sha256(data).hexdigest()
            }
        )

    def get(self, key, max_bytes):
        response = self.client.get_object(
            Bucket=self.bucket,
            Key=key
        )

        stream = response["Body"]

        try:
            if response["ContentLength"] > max_bytes:
                raise ValueError("Download size limit exceeded")

            data = stream.read(max_bytes + 1)

            if len(data) > max_bytes:
                raise ValueError("Download size limit exceeded")

            if len(data) != response["ContentLength"]:
                raise ValueError("Incomplete object download")

        finally:
            stream.close()

        expected = response["Metadata"].get("sha256")
        actual = hashlib.sha256(data).hexdigest()

        if expected != actual:
            raise ValueError("R2 checksum mismatch")

        return data

    def delete_validation_object(self, key):
        if not key.startswith("validation/"):
            raise ValueError("Deletion outside validation prefix")

        self.client.delete_object(
            Bucket=self.bucket,
            Key=key
        )
