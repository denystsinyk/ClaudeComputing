#!/usr/bin/env bash
# Idempotently bootstrap the private, encrypted Terraform S3 state bucket.
# Run once per target AWS account (e.g., Sean's AWS account or a temporary dev account).
set -euo pipefail

AWS_REGION="${AWS_REGION:-us-east-1}"
ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
STATE_BUCKET="${TF_STATE_BUCKET:-sudosolver-tfstate-${ACCOUNT_ID}}"

echo "Bootstrapping Terraform state bucket '${STATE_BUCKET}' in region '${AWS_REGION}' (account ${ACCOUNT_ID})..."

if aws s3api head-bucket --bucket "${STATE_BUCKET}" 2>/dev/null; then
  echo "Bucket '${STATE_BUCKET}' already exists."
else
  if [ "${AWS_REGION}" = "us-east-1" ]; then
    aws s3api create-bucket --bucket "${STATE_BUCKET}" --region "${AWS_REGION}"
  else
    aws s3api create-bucket \
      --bucket "${STATE_BUCKET}" \
      --region "${AWS_REGION}" \
      --create-bucket-configuration LocationConstraint="${AWS_REGION}"
  fi
fi

aws s3api put-public-access-block \
  --bucket "${STATE_BUCKET}" \
  --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true

aws s3api put-bucket-versioning \
  --bucket "${STATE_BUCKET}" \
  --versioning-configuration Status=Enabled

aws s3api put-bucket-encryption \
  --bucket "${STATE_BUCKET}" \
  --server-side-encryption-configuration \
  '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'

cat <<EOF

Done. Next steps:
  1. Copy infra/environments/dev/backend.hcl.example to infra/environments/dev/backend.hcl
  2. Set bucket = "${STATE_BUCKET}" and region = "${AWS_REGION}"
  3. Run: ./infra/scripts/package_lambdas.sh
  4. Run: terraform -chdir=infra/environments/dev init -backend-config=backend.hcl
  5. Run: terraform -chdir=infra/environments/dev plan
EOF
