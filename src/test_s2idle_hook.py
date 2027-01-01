# SPDX-License-Identifier: MIT

"""Tests for the systemd sleep hook."""

import os
import runpy
import subprocess
import sys
import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch

from amd_debug.database import SleepDatabase
from amd_debug.prereq.base import PrerequisiteValidator
from amd_debug.validator import SleepValidator

HOOK = os.path.join(os.path.dirname(__file__), "amd_debug", "s2idle-hook")


class TestSystemdHook(unittest.TestCase):
    """Test hook dispatch and database reuse."""

    def test_pre_reuses_database(self):
        db = SleepDatabase(":memory:")
        timestamp = datetime(2025, 1, 1)
        db.start_cycle(timestamp)
        prereq = PrerequisiteValidator.__new__(PrerequisiteValidator)
        prereq.db = db

        def capture_prerequisites():
            db.record_prereq("prerequisite", "✓")
            db.record_debug("prerequisite debug")
            db.sync()

        prereq.run = MagicMock(side_effect=capture_prerequisites)
        main = runpy.run_path(HOOK)["main"]

        def prep(validator):
            validator.db.start_cycle(timestamp)
            validator.db.record_debug("cycle debug")
            validator.db.record_cycle_data("cycle", "✓")

        with patch("amd_debug.prereq.get_validator", return_value=prereq), patch(
            "amd_debug.validator.core.SleepDatabase"
        ) as new_database, patch(
            "amd_debug.validator.core.get_kernel_log"
        ), patch.object(SleepValidator, "prep", autospec=True, side_effect=prep), patch(
            "amd_debug.validator.core.toggle_pm_debug"
        ) as toggle:
            main("pre", False)
            main("pre", False)

        new_database.assert_not_called()
        prereq.run.assert_called_once()
        self.assertEqual(toggle.call_count, 2)
        self.assertEqual(db.get_last_prereq_ts(), 20250101000000)
        self.assertEqual(
            [row[0] for row in db.report_debug(timestamp)],
            ["prerequisite debug", "cycle debug", "cycle debug"],
        )
        self.assertEqual(db.report_cycle_data(timestamp), "✓ cycle\n✓ cycle\n")

    def test_post_creates_database_without_prerequisites(self):
        main = runpy.run_path(HOOK)["main"]
        with patch("amd_debug.prereq.get_validator") as get_validator, patch(
            "amd_debug.validator.core.SleepDatabase"
        ) as new_database, patch(
            "amd_debug.validator.core.get_kernel_log"
        ), patch.object(SleepValidator, "systemd_post_hook") as post:
            main("post", False)

        get_validator.assert_not_called()
        new_database.assert_called_once_with()
        post.assert_called_once_with()

    def test_hook_does_not_import_report_dependencies(self):
        code = """
import runpy
import sys
from unittest.mock import patch
main = runpy.run_path(sys.argv[1])["main"]
with patch("amd_debug.validator.SleepValidator"), patch("amd_debug.prereq.get_validator"):
    main(sys.argv[2], False)
assert not any(name in sys.modules for name in ("amd_debug.sleep_report", "pandas", "matplotlib"))
"""
        for action in ("pre", "post"):
            with self.subTest(action=action):
                subprocess.run([sys.executable, "-c", code, HOOK, action], check=True)


if __name__ == "__main__":
    unittest.main()
