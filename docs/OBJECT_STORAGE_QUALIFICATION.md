# Object storage qualification (MinIO and AWS S3)

The S3-compatible storage backend is exercised end to end by a committed contract test that
runs against a real endpoint. It is skipped unless the endpoint is configured, so ordinary
CI stays hermetic, and it is the same test for MinIO and AWS S3 — only the endpoint and
credentials differ.

The contract covers content-addressed `put` with digest verification, exact byte
round-trip, quarantine/restore, `HeadBucket` readiness, and the direct browser presigned
upload → finalize → verify flow.

## MinIO (local, verified)

```bash
docker run -d --name studio-minio -p 9000:9000 \
  -e MINIO_ROOT_USER=studiominio -e MINIO_ROOT_PASSWORD=studiominio123 \
  minio/minio server /data
docker run --rm --network host --entrypoint sh minio/mc -c \
  "mc alias set local http://localhost:9000 studiominio studiominio123 && \
   mc mb --ignore-existing local/studio-media"

STUDIO_S3_TEST_ENDPOINT=http://localhost:9000 \
STUDIO_S3_TEST_BUCKET=studio-media \
STUDIO_S3_TEST_ACCESS_KEY_ID=studiominio \
STUDIO_S3_TEST_SECRET_ACCESS_KEY=studiominio123 \
STUDIO_S3_TEST_REGION=us-east-1 \
  pytest tests/test_s3_live.py -v
```

This passes today: the storage backend, readiness probe, and presigned browser-upload path
all work against a real S3 API.

## AWS S3

Run the same test against a real bucket. Omit `STUDIO_S3_TEST_ENDPOINT` so boto3 targets AWS,
and supply an IAM principal with `s3:GetObject/PutObject/DeleteObject/ListBucket` on the
bucket:

```bash
STUDIO_S3_TEST_BUCKET=your-bucket \
STUDIO_S3_TEST_ACCESS_KEY_ID=AKIA... \
STUDIO_S3_TEST_SECRET_ACCESS_KEY=... \
STUDIO_S3_TEST_REGION=us-east-1 \
  pytest tests/test_s3_live.py -v
```

For SSE-KMS buckets, set the deployment's `STUDIO_S3_SERVER_SIDE_ENCRYPTION=aws:kms` and
`STUDIO_S3_KMS_KEY_ID`; the presigned upload forwards the encryption headers so the object
lands encrypted.

## Deployment configuration

Runtime configuration uses the `STUDIO_S3_*` settings (not the `_TEST_` names); see
`.env.example`. Install the `object-storage` extra outside the bundled image.
