"""Preview or publish validated problem ZIPs to the private artifacts bucket."""

import argparse
from pathlib import Path

from botocore.exceptions import BotoCoreError, ClientError

from backend.aws.problem_catalog import problem_key
from backend.jobs import LocalDockerExecutor
from backend.package_validation import PackageValidator, ValidationError
from backend.problem_archive import build_problem_zip
from backend.problem_packages import PackageError, load_problem


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("problems", nargs="+", help="problem IDs under examples/")
    parser.add_argument("--bucket", help="private artifacts bucket (required with --apply)")
    parser.add_argument("--apply", action="store_true", help="validate with Docker and publish")
    args = parser.parse_args()
    if args.apply and not args.bucket:
        parser.error("--apply requires --bucket")

    examples = Path(__file__).resolve().parents[1] / "examples"
    packages = []
    try:
        for problem_id in dict.fromkeys(args.problems):
            package = load_problem(examples, problem_id)
            packages.append((package, build_problem_zip(package)))
    except PackageError as exc:
        parser.exit(1, f"{problem_id}: invalid problem package: {exc}\n")

    if not args.apply:
        for package, archive in packages:
            print(f"Would publish {problem_key(package.id)} ({len(archive)} bytes)")
        return

    validator = PackageValidator(LocalDockerExecutor())
    for package, _ in packages:
        try:
            validator.validate(package)
        except ValidationError as exc:
            parser.exit(1, f"{package.id}: validation failed: {exc}\n")

    import boto3

    s3 = boto3.client("s3")
    for package, archive in packages:
        key = problem_key(package.id)
        try:
            s3.put_object(
                Bucket=args.bucket,
                Key=key,
                Body=archive,
                ContentType="application/zip",
                ServerSideEncryption="AES256",
            )
        except (BotoCoreError, ClientError) as exc:
            parser.exit(1, f"{package.id}: upload failed: {exc}\n")
        print(f"Published s3://{args.bucket}/{key}")


if __name__ == "__main__":
    main()
