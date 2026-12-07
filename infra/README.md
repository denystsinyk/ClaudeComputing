# SudoSolver AWS Infrastructure (`infra/`)

Terraform declarations for the `dev` AWS environment (`RFC.md` Target Architecture).

## Module layout

- `modules/networking`: VPC, private subnets, S3 Gateway Endpoint (`$0`; its endpoint policy limits runner tasks to `jobs/*/input.zip` reads, `jobs/*/results.json` writes in the artifacts bucket, and ECR image layers), and toggleable ECR/Logs Interface VPC Endpoints (`single_az_endpoints = true` by default to minimize course credit usage; no NAT Gateways).
- `modules/data`: `SudoSolver` DynamoDB table (`PK`, `SK`, `GSI1`) and private S3 artifacts bucket with lifecycle expiration on `jobs/*`.
- `modules/queues`: `execution` SQS queue with a dead-letter queue.
- `modules/execution`: ECR repository, CloudWatch Log Groups, ECS Cluster, Fargate runner task definition (no task IAM role, read-only rootfs, dropped capabilities), Dispatcher Lambda, Finalizer Lambda, and EventBridge rules.
- `modules/api_auth`: Invite-only Cognito User Pool (`allow_admin_create_user_only = true`), API Gateway HTTP API with Cognito JWT authorizer, and the API Lambda (`backend.aws.api.lambda_handler`). It uses the backend zip from `./infra/scripts/package_lambdas.sh` when present, otherwise a placeholder that only answers `/health`. Published problem packages live in the private artifacts bucket.
- `modules/frontend`: Private S3 static site bucket + CloudFront distribution with Origin Access Control (OAC).
- `modules/oidc_github`: GitHub Actions OIDC provider and scoped `ecr-push` / `deploy` IAM roles (no long-lived AWS keys in GitHub secrets).
- `environments/dev`: Root module wiring all components together.

The API admits up to `max_queued_jobs` waiting jobs (default 32), independently
of the running-task limit. A full queue returns `409 execution_queue_full`.
The finalizer recovers jobs sent to the dead-letter queue and periodically fails
queued jobs that have not started after 10 minutes so users can try again.

## Account migration note

The target deployment account is **Sean Milliken's AWS account**. Placeholders (`sudosolver-tfstate-placeholder-acct`) are used in `backend.hcl.example`. Because account IDs are resolved dynamically via `aws_caller_identity`, migrating from a temporary test account to Sean's account only requires running `bootstrap_state.sh` in Sean's account and updating `backend.hcl` / GitHub repository variables.

## Fresh-clone bootstrap & deployment

Prerequisites: Terraform `>= 1.10.0`, AWS CLI v2, Docker, and an authorized AWS IAM identity.

1. **Bootstrap the Terraform state bucket** (once per AWS account):
   ```sh
   ./infra/scripts/bootstrap_state.sh
   ```
2. **Configure backend and variables**:
   ```sh
   cp infra/environments/dev/backend.hcl.example infra/environments/dev/backend.hcl
   cp infra/environments/dev/terraform.tfvars.example infra/environments/dev/terraform.tfvars
   # Edit backend.hcl with the bucket printed by bootstrap_state.sh
   ```
3. **Package the Python execution Lambdas (`Dispatcher` and `Finalizer`)**:
   ```sh
   ./infra/scripts/package_lambdas.sh
   ```
4. **Initialize, review plan, and apply**:
   ```sh
   terraform -chdir=infra/environments/dev init -backend-config=backend.hcl
   terraform -chdir=infra/environments/dev plan
   terraform -chdir=infra/environments/dev apply
   ```
5. **[Publish the catalog](../docs/problem-package.md#publish-to-the-private-catalog)** using the `artifacts_bucket_name` Terraform output. A fresh artifacts bucket has an empty catalog until this step.
6. **Create an invite-only Cognito test user** (public self-signup is disabled):
   ```sh
   POOL_ID="$(terraform -chdir=infra/environments/dev output -raw cognito_user_pool_id)"
   aws cognito-idp admin-create-user --user-pool-id "$POOL_ID" --username "student@example.edu"
   ```
7. **Clean up between work sessions to save AWS credits** (interface VPC endpoints accrue ~$21.60/month in single-AZ mode while provisioned):
   ```sh
   terraform -chdir=infra/environments/dev destroy
   ```

## Validation without AWS credentials

```sh
terraform fmt -check -recursive infra
terraform -chdir=infra/environments/dev init -backend=false
terraform -chdir=infra/environments/dev validate
```

## GitHub Actions CI/CD Variables (OIDC)

Configure these GitHub **Repository Variables** (Settings → Secrets and variables → Actions → Variables) after bootstrapping and applying `infra/environments/dev` in Sean's AWS account (no long-lived AWS keys are stored in Secrets):

| Variable | Description | Source |
| --- | --- | --- |
| `AWS_REGION` | AWS deployment region (default `us-east-1`) | `us-east-1` |
| `TF_STATE_BUCKET` | Private Terraform state S3 bucket | Printed by `bootstrap_state.sh` |
| `AWS_ECR_ROLE_ARN` | OIDC role for push-to-main ECR image pushes | `terraform output -raw github_ecr_role_arn` |
| `AWS_DEPLOY_ROLE_ARN` | OIDC role for manual `Deploy Dev Stack` workflow | `terraform output -raw github_deploy_role_arn` |
| `ECR_REPOSITORY` | ECR repository name (`sudosolver-dev-runner`) | `sudosolver-dev-runner` |

Workflows:
- **PR Checks** (`.github/workflows/pr-checks.yml`): Runs frontend tests/build, Python `ruff`/`pytest`, Docker runner smoke check, and `terraform fmt`/`validate`.
- **Build Artifacts & Push Runner** (`.github/workflows/cd-artifacts.yml`): On push to `main`, builds `frontend/dist` artifact and builds/pushes the `linux/amd64` runner image to ECR (skips ECR push safely until `AWS_ECR_ROLE_ARN` and `ECR_REPOSITORY` are set).
- **Deploy Dev Stack (Manual OIDC)** (`.github/workflows/deploy-dev.yml`): `workflow_dispatch` supporting `plan` or `apply`, Lambda zip packaging, and S3/CloudFront frontend deployment.
