import io
from pathlib import Path
from zipfile import ZipFile

import boto3
import pytest

from backend.problem_archive import build_problem_zip, read_problem_zip
from backend.problem_packages import PackageError, list_problems, load_problem
from backend.publish_catalog import main

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"


def test_archives_round_trip_all_catalog_packages() -> None:
    for package in list_problems(EXAMPLES):
        assert read_problem_zip(package.id, build_problem_zip(package)) == package


def test_archive_rejects_files_not_declared_in_the_manifest() -> None:
    package = load_problem(EXAMPLES, "task-store")
    data = io.BytesIO(build_problem_zip(package))
    with ZipFile(data, "a") as archive:
        archive.writestr("../extra.py", "pass")
    with pytest.raises(PackageError, match="unexpected problem archive files"):
        read_problem_zip(package.id, data.getvalue())


def test_publish_defaults_to_a_dry_run(monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    def unexpected_client(*args, **kwargs):
        pytest.fail("Dry-run publishing should not create an AWS client")

    monkeypatch.setattr(boto3, "client", unexpected_client)
    monkeypatch.setattr("sys.argv", ["publish_catalog", "task-store"])
    main()
    assert "Would publish problems/public/task-store/package.zip" in capsys.readouterr().out
