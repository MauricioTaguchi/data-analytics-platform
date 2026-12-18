"""Trace the fixture's chosen engine with DDL mocked and connections prohibited."""
import os
import runpy
import sys
import unittest
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from sqlalchemy import MetaData
from sqlalchemy.engine import Engine

BACKEND = Path(__file__).resolve().parents[1]


class FixtureIsolationTest(unittest.TestCase):
    def test_inherited_database_is_never_selected_for_ddl(self):
        with TemporaryDirectory(prefix="test-config-") as directory, chdir(directory):
            fake = Path.cwd() / "sentinel.sqlite"
            env = dict(ENVIRONMENT="test", DATABASE_URL="sqlite:///" + str(fake), HOME=directory,
                       TMPDIR=directory, UPLOAD_DIR=directory, REPORT_DIR=directory, CELERY_EAGER="true")
            with (
                patch.dict(os.environ, env, clear=True),
                patch.object(Engine, "connect", side_effect=AssertionError("Connections are disabled")),
                patch.object(MetaData, "drop_all") as drop,
                patch.object(MetaData, "create_all"),
            ):
                namespace = runpy.run_path(str(BACKEND / "tests" / "conftest.py"))
                reset = namespace["reset_database"].__wrapped__
                list(reset())
                self.assertFalse(fake.exists())
                for call in drop.call_args_list:
                    engine = call.kwargs.get("bind") or call.args[0]
                    self.assertNotEqual(engine.url.database, str(fake),
                                        "Fixture tried to reset the inherited database")


if __name__ == "__main__":
    sys.path.insert(0, str(BACKEND))
    unittest.main()
