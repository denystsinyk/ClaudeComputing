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

The target deployment account is **Sean Milliken's AWS account**. Follow the
first-deployment steps with credentials for that account. Point your local
backend configuration at its state bucket and configure GitHub with that bucket
and the new role ARNs.

## First deployment to a fresh AWS account

Prerequisites: Terraform `>= 1.10.0`, AWS CLI v2, Docker, `uv`, and an
authorized AWS IAM identity. Run the commands from the repository root. Both
GitHub Actions AWS roles trust workflow runs from `main`.

1. **Confirm the target account and bootstrap the state bucket** (once per AWS
   account). Use the same AWS region in `backend.hcl`, `terraform.tfvars`, and
   the GitHub variables. The sample configuration uses `us-east-1`.
   ```sh
   export AWS_REGION=us-east-1
   aws sts get-caller-identity
   ./infra/scripts/bootstrap_state.sh
   ```
2. **Configure backend and variables**:
   ```sh
   cp infra/environments/dev/backend.hcl.example infra/environments/dev/backend.hcl
   cp infra/environments/dev/terraform.tfvars.example infra/environments/dev/terraform.tfvars
   # Edit backend.hcl with the bucket printed by bootstrap_state.sh
   ```
3. **Package the API, Dispatcher, and Finalizer Lambdas**:
   ```sh
   ./infra/scripts/package_lambdas.sh
   ```
4. **Create the stack with your local AWS credentials.** This first apply
   creates the ECR repository and the OIDC roles that GitHub needs. The runner
   cannot start until its image has been pushed.
   ```sh
   terraform -chdir=infra/environments/dev init -backend-config=backend.hcl
   terraform -chdir=infra/environments/dev plan -out=bootstrap.tfplan
   # Review the plan before applying.
   terraform -chdir=infra/environments/dev apply bootstrap.tfplan
   ```
5. **Set the [GitHub repository variables](#github-actions-cicd-variables-oidc)**
   using the state bucket and outputs from the first apply.
6. **Push the runner image.** In GitHub Actions, run **Build Artifacts & Push
   Runner** from `main`. Check that the **Build and push runner image to ECR**
   step succeeded rather than being skipped. Copy the full commit SHA from
   that run; the workflow publishes it as an image tag alongside `latest`.
7. **Deploy the tested image and publish the site.** Run **Deploy Dev Stack
   (Manual OIDC)** from `main` with `terraform_action=plan` and
   `runner_image_tag` set to the SHA from step 6. Review the plan, then run the
   workflow with `terraform_action=apply`, the same SHA, and `deploy_frontend`
   enabled. Keep `main` on the image build's commit for these runs so the
   Lambda and frontend code come from the same revision.
8. **[Publish the catalog](../docs/problem-package.md#publish-to-the-private-catalog)**
   using the `artifacts_bucket_name` Terraform output. A fresh artifacts
   bucket is empty until this step.
9. **Invite a Cognito test user and verify the deployment** (public self-signup
   is disabled):
   ```sh
   POOL_ID="$(terraform -chdir=infra/environments/dev output -raw cognito_user_pool_id)"
   aws cognito-idp admin-create-user --user-pool-id "$POOL_ID" --username "student@example.edu"
   ```
   Open the URL from the `cloudfront_domain_name` Terraform output over HTTPS.
   Sign in, open a problem, edit and reload a saved workspace, run visible
   tests, and confirm that a hidden-test submission reaches a verdict and
   appears in submission history.

### Teardown

Clean up between work sessions to save AWS credits (interface VPC endpoints
accrue ~$21.60/month in single-AZ mode while provisioned):

```sh
terraform -chdir=infra/environments/dev destroy
```

Recreating the stack after teardown requires pushing the runner image and
publishing the catalog again.

## Validation without AWS credentials

```sh
terraform fmt -check -recursive infra
terraform -chdir=infra/environments/dev init -backend=false
terraform -chdir=infra/environments/dev validate
```

## GitHub Actions CI/CD Variables (OIDC)

Configure these GitHub **Repository Variables** (Settings → Secrets and variables → Actions → Variables) after the first apply. Read the Terraform outputs with `terraform -chdir=infra/environments/dev output -raw <output_name>`. The workflows use OIDC, so no AWS access keys are needed in GitHub.

| Variable | Description | Source |
| --- | --- | --- |
| `AWS_REGION` | AWS deployment region (default `us-east-1`) | Same as `aws_region` and the state bucket region |
| `TF_STATE_BUCKET` | Private Terraform state S3 bucket | Printed by `bootstrap_state.sh` |
| `AWS_ECR_ROLE_ARN` | OIDC role for push-to-main ECR image pushes | `github_ecr_role_arn` output |
| `AWS_DEPLOY_ROLE_ARN` | OIDC role for manual `Deploy Dev Stack` workflow | `github_deploy_role_arn` output |
| `ECR_REPOSITORY` | ECR repository name, without the registry hostname | Last path segment of the `ecr_repository_url` output (`sudosolver-dev-runner` by default) |
| `CREATE_OIDC_PROVIDER` | Optional. Set to `false` if the account already had a GitHub OIDC provider (match `create_oidc_provider` in `terraform.tfvars`) | `true` when unset |
| `BUDGET_ALERT_EMAIL` | Optional. Email for the monthly AWS cost budget alerts; leave unset to skip the budget | Same value as `budget_alert_email` in `terraform.tfvars` |

Workflows:
- **PR Checks** (`.github/workflows/pr-checks.yml`): Runs frontend tests/build, Python `ruff`/`pytest`, Docker runner smoke check, and `terraform fmt`/`validate`.
- **Build Artifacts & Push Runner** (`.github/workflows/cd-artifacts.yml`): On push to `main`, builds `frontend/dist` artifact and builds/pushes the `linux/amd64` runner image to ECR (skips ECR push safely until `AWS_ECR_ROLE_ARN` and `ECR_REPOSITORY` are set).
- **Deploy Dev Stack (Manual OIDC)** (`.github/workflows/deploy-dev.yml`): `workflow_dispatch` supporting `plan` or `apply`, Lambda zip packaging, and S3/CloudFront frontend deployment.
