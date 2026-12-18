"""Run the CSV checks on synthetic rows, without loading checkout fixtures."""
import os
import sys
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pytest


def main():
    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here.parent))
    with TemporaryDirectory(prefix="csv-only-") as directory, chdir(directory):
        root = Path.cwd()
        isolated = dict(
            ENVIRONMENT="test", DATABASE_URL="sqlite:///:memory:", CELERY_EAGER="true",
            REDIS_URL=f"unix://{root}/unused.sock", UPLOAD_DIR=str(root / "uploads"),
            REPORT_DIR=str(root / "reports"), TMPDIR=str(root), HOME=str(root),
            PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
        )
        with patch.dict(os.environ, isolated, clear=True), patch("tempfile.tempdir", str(root)):
            return pytest.main([str(here / "test_csv_integrity.py"), "-q", "--tb=short",
                                "--noconftest", "-p", "no:cacheprovider"])


if __name__ == "__main__":
    raise SystemExit(main())
