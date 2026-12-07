"""Read published problem packages from the private artifacts bucket."""

from contextlib import closing
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from backend.problem_archive import MAX_PACKAGE_ZIP_BYTES, read_problem_zip
from backend.problem_packages import PROBLEM_ID, ProblemPackage

CATALOG_PREFIX = "problems/public/"
PACKAGE_SUFFIX = "/package.zip"


def problem_key(problem_id: str) -> str:
    return f"{CATALOG_PREFIX}{problem_id}{PACKAGE_SUFFIX}"


class S3ProblemCatalog:
    def __init__(self, s3: Any, bucket: str) -> None:
        self._s3 = s3
        self._bucket = bucket

    def list(self) -> list[ProblemPackage]:
        problem_ids = set()
        try:
            paginator = self._s3.get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=self._bucket, Prefix=CATALOG_PREFIX):
                for entry in page.get("Contents", []):
                    key = entry["Key"]
                    if key.endswith(PACKAGE_SUFFIX):
                        problem_id = key.removeprefix(CATALOG_PREFIX).removesuffix(PACKAGE_SUFFIX)
                        if PROBLEM_ID.fullmatch(problem_id):
                            problem_ids.add(problem_id)
        except (BotoCoreError, ClientError) as exc:
            raise OSError("could not list catalog") from exc
        return [
            package for problem_id in sorted(problem_ids)
            if (package := self.get(problem_id)) is not None
        ]

    def get(self, problem_id: str) -> ProblemPackage | None:
        if not PROBLEM_ID.fullmatch(problem_id):
            return None
        try:
            response = self._s3.get_object(Bucket=self._bucket, Key=problem_key(problem_id))
            with closing(response["Body"]) as source:
                data = source.read(MAX_PACKAGE_ZIP_BYTES + 1)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in {"NoSuchKey", "404", "NotFound"}:
                return None
            raise OSError("could not read catalog package") from exc
        except BotoCoreError as exc:
            raise OSError("could not read catalog package") from exc
        return read_problem_zip(problem_id, data)
