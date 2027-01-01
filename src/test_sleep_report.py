# SPDX-License-Identifier: MIT

"""
This module contains unit tests for the s2idle tool in the amd-debug-tools package.
"""

import math
import os
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch

import pandas as pd
from markupsafe import Markup

from amd_debug.sleep_report import (
    SleepReport,
    format_as_human,
    format_as_seconds,
    format_gpio_as_str,
    format_irq_as_str,
    format_percent,
    format_timedelta,
    format_watts,
    parse_hw_sleep,
    remove_duplicates,
)


class TestSleepReportUtils(unittest.TestCase):
    """Unit tests for the sleep report utilities."""

    def test_remove_duplicates(self):
        """Test the remove_duplicates function."""
        self.assertEqual(remove_duplicates("1, 2, 2, 3"), [1, 2, 3])
        self.assertEqual(remove_duplicates("4 4 5 6"), [4, 5, 6])
        self.assertEqual(remove_duplicates(""), [])

    def test_format_gpio_as_str(self):
        """Test the format_gpio_as_str function."""
        self.assertEqual(format_gpio_as_str("1, 2, 2, 3"), "1, 2, 3")
        self.assertEqual(format_gpio_as_str("4 4 5 6"), "4, 5, 6")
        self.assertEqual(format_gpio_as_str(""), "")

    @patch("amd_debug.wake.read_file")
    @patch("os.path.exists")
    @patch("os.listdir")
    @patch("os.walk")
    def test_format_irq_as_str(
        self, _mock_os_walk, _mock_os_listdir, mock_os_path_exists, mock_read_file
    ):
        """Test the format_irq_as_str function."""
        mock_read_file.side_effect = lambda path: {
            "/sys/kernel/irq/20/chip_name": "",
            "/sys/kernel/irq/20/actions": "",
            "/sys/kernel/irq/20/wakeup": "disabled",
        }.get(path, "")

        # Mocking os.path.exists
        mock_os_path_exists.return_value = False

        self.assertEqual(format_irq_as_str("20"), "Disabled interrupt")
        self.assertEqual(format_irq_as_str(""), "")

    def test_format_as_human(self):
        """Test the format_as_human function."""
        self.assertEqual(
            format_as_human("20231010123045"),
            datetime(2023, 10, 10, 12, 30, 45),
        )
        with self.assertRaises(ValueError):
            format_as_human("invalid_date")

    def test_format_as_seconds(self):
        """Test the format_as_seconds function."""
        self.assertEqual(
            format_as_seconds("20231010123045"),
            datetime(2023, 10, 10, 12, 30, 45).timestamp(),
        )
        with self.assertRaises(ValueError):
            format_as_seconds("invalid_date")

    def test_format_watts(self):
        """Test the format_watts function."""
        self.assertEqual(format_watts(12.3456), "12.35W")
        self.assertEqual(format_watts(0), "0.00W")

    def test_format_percent(self):
        """Test the format_percent function."""
        self.assertEqual(format_percent(12.3456), "12.35%")
        self.assertEqual(format_percent(0), "0.00%")

    def test_format_timedelta(self):
        """Test the format_timedelta function."""
        self.assertEqual(format_timedelta(3600), "1:00:00")
        self.assertEqual(format_timedelta(3661), "1:01:01")

    def test_parse_hw_sleep(self):
        """Test the parse_hw_sleep function."""
        self.assertEqual(parse_hw_sleep(0.5), 50)
        self.assertEqual(parse_hw_sleep(1.0), 100)
        self.assertEqual(parse_hw_sleep(1.5), 0)


class TestSleepReport(unittest.TestCase):
    """Unit tests for the SleepReport class."""

    @patch("amd_debug.sleep_report.SleepDatabase")
    def setUp(self, MockSleepDatabase):
        """Set up a mock SleepReport instance for testing."""
        self.mock_db = MockSleepDatabase.return_value
        self.mock_db.report_summary_dataframe.return_value = pd.DataFrame(
            {
                "t0": [datetime(2023, 10, 10, 12, 0, 0).strftime("%Y%m%d%H%M%S")],
                "t1": [datetime(2023, 10, 10, 12, 30, 0).strftime("%Y%m%d%H%M%S")],
                "hw": [50],
                "requested": [1],
                "gpio": ["1, 2"],
                "wake_irq": ["1"],
                "b0": [90],
                "b1": [85],
                "full": [100],
            }
        )
        self.since = datetime(2023, 10, 9, 0, 0, 0)
        self.until = datetime(2023, 10, 12, 0, 0, 0)
        self.report = SleepReport(
            since=self.since,
            until=self.until,
            fname=None,
            fmt="txt",
            tool_debug=False,
            report_debug=False,
        )

    def test_analyze_duration(self):
        """Test the analyze_duration method."""
        self.report.analyze_duration(
            index=0,
            t0=datetime(2023, 10, 10, 12, 0, 0),
            t1=datetime(2023, 10, 10, 12, 30, 0),
            requested=20,
            hw=50,
        )
        self.assertEqual(len(self.report.failures), 2)

    def test_analyze_duration_longer_than_a_day(self):
        """Test that the reported duration includes full days."""
        self.report.analyze_duration(
            index=0,
            t0=datetime(2023, 10, 10, 12, 0, 0),
            t1=datetime(2023, 10, 12, 14, 0, 0),
            requested=math.nan,
            hw=50,
        )
        self.assertIn("asleep for 2 days, 2:00:00,", self.report.failures[-1][2])

    @patch("amd_debug.sleep_report.Environment")
    @patch("amd_debug.sleep_report.FileSystemLoader")
    def test_build_template(self, _mock_fsl, mock_env):
        """Test the build_template method."""
        mock_template = mock_env.return_value.get_template.return_value
        mock_template.render.return_value = "Rendered Template"
        result = self.report.build_template(inc_prereq=False)
        self.assertEqual(result, "Rendered Template")

    @patch("amd_debug.sleep_report.Environment")
    @patch("amd_debug.sleep_report.FileSystemLoader")
    def test_build_template_fchown_called_while_fd_open(self, _mock_fsl, mock_env):
        """Test that fchown is called before the file descriptor is closed.

        When SUDO_UID/SUDO_GID are set, os.fchown must be called inside the
        'with os.fdopen(...)' block so that the file descriptor is still valid.
        Calling it after the block exits causes OSError (Bad file descriptor).
        """
        mock_template = mock_env.return_value.get_template.return_value
        mock_template.render.return_value = "Rendered Template"

        with tempfile.TemporaryDirectory() as tmpdir:
            fname = os.path.join(tmpdir, "report.txt")
            self.report.fname = fname

            with patch.dict(
                "os.environ", {"SUDO_UID": "1000", "SUDO_GID": "1000"}
            ), patch("os.fchown") as mock_fchown:
                self.report.build_template(inc_prereq=False)
                # fchown must have been called exactly once with the real fd
                mock_fchown.assert_called_once()
                _fd, uid, gid = mock_fchown.call_args[0]
                self.assertEqual(uid, 1000)
                self.assertEqual(gid, 1000)

    @patch("matplotlib.pyplot.savefig")
    def test_build_battery_chart(self, mock_savefig):
        """Test the build_battery_chart method."""
        self.report.build_battery_chart()
        self.assertIsNotNone(self.report.battery_svg)
        mock_savefig.assert_called_once()

    @patch("matplotlib.pyplot.savefig")
    def test_build_hw_sleep_chart(self, mock_savefig):
        """Test the build_hw_sleep_chart method."""
        self.report.build_hw_sleep_chart()
        self.assertIsNotNone(self.report.hwsleep_svg)
        mock_savefig.assert_called_once()

    @patch("matplotlib.pyplot.savefig")
    def test_build_charts_without_display(self, mock_savefig):
        """Charts can be built when DISPLAY environment variable is missing."""
        import matplotlib

        with patch.dict("os.environ", {}, clear=True):
            self.report.build_battery_chart()
            self.report.build_hw_sleep_chart()
            self.assertIsNotNone(self.report.battery_svg)
            self.assertIsNotNone(self.report.hwsleep_svg)
            self.assertEqual(matplotlib.get_backend().lower(), "agg")

    def test_pre_process_dataframe_zero_duration(self):
        """Test the pre_process_dataframe method when t0 and t1 are the same."""
        # Mock the dataframe with t0 and t1 being the same
        self.report.df = pd.DataFrame(
            {
                "t0": [datetime(2023, 10, 10, 12, 0, 0).strftime("%Y%m%d%H%M%S")],
                "t1": [datetime(2023, 10, 10, 12, 0, 0).strftime("%Y%m%d%H%M%S")],
                "hw": [50],
                "requested": [1],
                "gpio": ["1, 2"],
                "wake_irq": ["1"],
                "b0": [90],
                "b1": [85],
                "full": [100],
            }
        )

        # Call the method
        self.report.pre_process_dataframe()

        # Verify the dataframe was processed correctly
        self.assertTrue(
            self.report.df["Duration"].isna().iloc[0]
        )  # Duration should be NaN
        self.assertTrue(
            math.isnan(self.report.df["Hardware Sleep"].iloc[0])
        )  # Hardware Sleep should be NaN

    def test_battery_ave_rate(self):
        """Test the pre_process_dataframe Average Power calculation."""
        self.report.df = pd.DataFrame(
            {
                "t0": [datetime(2023, 10, 10, 12, 0, 0).strftime("%Y%m%d%H%M%S")],
                "t1": [datetime(2023, 10, 10, 13, 0, 0).strftime("%Y%m%d%H%M%S")],
                "hw": [50],
                "requested": [1],
                "gpio": ["1, 2"],
                "wake_irq": ["1"],
                "b0": [90000000],
                "b1": [85000000],
                "full": [100000000],
            }
        )
        self.report.pre_process_dataframe()
        batt_ave_rate = self.report.df["Average Power"].iloc[0]
        self.assertAlmostEqual(batt_ave_rate, -5, places=3)

    def test_get_prereq_data_preserves_markup_for_html_tables(self):
        """Ensure HTML prerequisite tables remain Markup and are not escaped."""
        self.report.format = "html"
        self.report.debug = True
        self.mock_db.get_last_prereq_ts.return_value = "20231010123045"
        self.mock_db.report_prereq.return_value = []
        table_text = "DMI|value\nfoo|bar"
        self.mock_db.report_debug.return_value = [(table_text, 6)]

        prereq, _t0, prereq_debug = self.report.get_prereq_data()

        self.assertEqual(prereq, [])
        self.assertEqual(len(prereq_debug), 1)
        self.assertIsInstance(prereq_debug[0]["data"], Markup)
        self.assertIn("<table", str(prereq_debug[0]["data"]))
        self.assertNotIn("&lt;table", str(prereq_debug[0]["data"]))

    def _make_html_report(self):
        """Create a fresh SleepReport configured for HTML debug output."""
        self.mock_db.report_summary_dataframe.return_value = pd.DataFrame(
            {
                "t0": [datetime(2023, 10, 10, 12, 0, 0).strftime("%Y%m%d%H%M%S")],
                "t1": [datetime(2023, 10, 10, 12, 30, 0).strftime("%Y%m%d%H%M%S")],
                "hw": [50],
                "requested": [1],
                "gpio": ["1, 2"],
                "wake_irq": ["1"],
                "b0": [90],
                "b1": [85],
                "full": [100],
            }
        )
        with patch("amd_debug.sleep_report.SleepDatabase", return_value=self.mock_db):
            return SleepReport(
                since=self.since,
                until=self.until,
                fname=None,
                fmt="html",
                tool_debug=False,
                report_debug=True,
            )

    def test_html_debug_data_preserves_whitespace(self):
        """Ensure non-tabular multiline and indented debug entries keep whitespace in HTML."""
        self.mock_db.report_cycle_data.return_value = ""
        self.mock_db.report_power_rails.return_value = []
        raw_multiline = "Line 1\nLine 2    aligned\n"
        indented = "  \t active trip: 80.0°C"
        edid_block = (
            "EDID for /sys/class/drm/card0-eDP-1/edid:\n"
            "│ edid-decode (hex):\n"
            "│   00 ff ff ff\n"
            "└─Checksum: 0x00\n"
        )
        self.mock_db.report_debug.return_value = [
            ("ACPI Lid (/proc/acpi/button/lid/LID/state): open", 6),
            (raw_multiline, 6),
            (indented, 6),
            (edid_block, 6),
        ]

        report = self._make_html_report()
        rendered = report.build_template(inc_prereq=False)

        self.assertIn("#debugdata div {\n            white-space: pre-wrap;", rendered)
        self.assertIn("#debugdata table {\n            white-space: normal;", rendered)
        self.assertIn(f'<div class="○">{raw_multiline.rstrip(chr(10))}</div>', rendered)
        self.assertIn(f'<div class="○">{indented}</div>', rendered)
        self.assertIn(f'<div class="○">{edid_block.rstrip(chr(10))}</div>', rendered)

    def test_html_debug_data_converts_tables(self):
        """Ensure tabular cycle debug entries render as HTML tables."""
        self.mock_db.report_cycle_data.return_value = ""
        self.mock_db.report_power_rails.return_value = [
            ("20231010120000", "VDDCR_SOC", 0.0, 1800000.0, 1.0),
        ]
        pci_power = (
            "PCI Slot|Driver|Runtime status|D3cold allowed\n"
            "0000:00:00.0|amd_nb|active|0\n"
            "0000:02:00.0|iwlwifi|suspended|1\n"
        )
        cstate_table = (
            "C-state (suspend counters)|Name|Time (us)|Entries\n"
            "state0|POLL|0|0\n"
            "state2|C2|500000|4\n"
        )
        smu_stats = (
            "=== SMU Statistics ===\n"
            "Table Version: 3\n"
            "Last S0i3 Status: Success\n"
            "=== Active time (in us) ===\n"
            "VDDCR              : 6191\n"
            "VDDCR_LP           : 762"
        )
        cstate_delta = (
            "C-state residency during the cycle\n"
            "│ C1: 0.10s (2 entries)\n"
            "│ C2: 1.50s (5 entries)\n"
        )
        wakeup_table = (
            "Wakeup Source|Linux Device|Status\nPower Button|LNXPWRBN:00|enabled\n"
        )
        self.mock_db.report_debug.return_value = [
            (pci_power, 6),
            (cstate_table, 6),
            (smu_stats, 6),
            (cstate_delta, 6),
            (wakeup_table, 6),
            ("PCI Slot note without pipes", 6),
        ]

        report = self._make_html_report()
        rendered = report.build_template(inc_prereq=False)

        # PCI power state table
        self.assertIn("D3cold allowed</th>", rendered)
        self.assertIn("<td>iwlwifi</td>", rendered)
        # C-state counters table
        self.assertIn("C-state (suspend counters)</th>", rendered)
        self.assertIn("<td>500000</td>", rendered)
        # SMU Statistics & Active time tables
        self.assertIn("SMU Statistics</th>", rendered)
        self.assertIn("<td>Table Version</td>", rendered)
        self.assertIn("Active time (in us)</th>", rendered)
        self.assertIn("<td>VDDCR</td>", rendered)
        self.assertIn("<td>6191</td>", rendered)
        # C-state residency delta tree table
        self.assertIn("C-state residency during the cycle</th>", rendered)
        self.assertIn("<td>0.10s (2 entries)</td>", rendered)
        # Wakeup Source table
        self.assertIn("Wakeup Source</th>", rendered)
        # Power Rail Consumption HTML table
        self.assertIn("Power Rail Consumption</th>", rendered)
        self.assertIn("<td>VDDCR_SOC</td>", rendered)
        self.assertIn("<td>Total</td>", rendered)
        # Prose mentioning "PCI Slot" falls back safely without crashing
        self.assertIn('<div class="○">PCI Slot note without pipes</div>', rendered)

    def test_html_prereq_tree_kv_converts_to_table(self):
        """Ensure prerequisite tree key-value entries convert cleanly to HTML tables."""
        self.report.format = "html"
        self.report.debug = True
        self.mock_db.get_last_prereq_ts.return_value = "20231010123045"
        self.mock_db.report_prereq.return_value = []
        i2c_hid = (
            "I2C HID devices:\n"
            '│ "MSFT0001:00 06CB:CE2D" [MSFT0001] : \\_SB_.I2C0.TPD0\n'
            '└─"ELAN0001:00" [ELAN0001] : \\_SB_.I2C1.TPL1\n'
        )
        self.mock_db.report_debug.return_value = [(i2c_hid, 6)]

        _prereq, _t0, prereq_debug = self.report.get_prereq_data()

        rendered = str(prereq_debug[0]["data"])
        self.assertIn("<table", rendered)
        self.assertIn("I2C HID devices</th>", rendered)
        self.assertIn('<td>"MSFT0001:00 06CB:CE2D" [MSFT0001]</td>', rendered)
        self.assertIn("<td>\\_SB_.I2C0.TPD0</td>", rendered)

    def test_convert_table_dataframe_edge_cases(self):
        """Test convert_table_dataframe deduplication and malformed table fallbacks."""
        gpio_table = "pin\tint|active\n0\t1|0\npin\tint|active\n1\t0|1\n"
        rendered = self.report.convert_table_dataframe(gpio_table)
        self.assertIsNotNone(rendered)
        self.assertEqual(rendered.count("active</th>"), 1)
        self.assertIn("<td>1</td>", rendered)

        # Mismatched column counts fall back to None
        mismatched = "ColA|ColB\na|b|c\n"
        self.assertIsNone(self.report.convert_table_dataframe(mismatched))

    def test_convert_sectioned_kv_dataframe_edge_cases(self):
        """Test sectioned key/value conversion with empty values, tight colons, and invalid blocks."""
        # Empty section, trailing colon (empty value), and colon without space
        content = (
            "=== Empty Section ===\n"
            "=== Metrics ===\n"
            "EmptyField:\n"
            "Tight:Value\n"
            "Normal: 42\n"
        )
        rendered = self.report.convert_sectioned_kv_dataframe(content)
        self.assertIsNotNone(rendered)
        self.assertNotIn("Empty Section", rendered)
        self.assertIn("Metrics</th>", rendered)
        self.assertIn("<td>EmptyField</td>", rendered)
        self.assertIn("<td>Tight</td>", rendered)
        self.assertIn("<td>Value</td>", rendered)

        # All-empty sections return None
        self.assertIsNone(
            self.report.convert_sectioned_kv_dataframe("=== Only Header ===\n")
        )
        # Non key-value line inside a section returns None
        self.assertIsNone(
            self.report.convert_sectioned_kv_dataframe(
                "=== Section ===\nnot a key value line\n"
            )
        )

    def test_convert_tree_kv_dataframe_edge_cases(self):
        """Test tree key/value conversion across prefixes and invalid shapes."""
        content = "Tree Title:\n├─ Alpha: 1\n└─ Beta:\n"
        rendered = self.report.convert_tree_kv_dataframe(content)
        self.assertIsNotNone(rendered)
        self.assertIn("Tree Title</th>", rendered)
        self.assertIn("<td>Alpha</td>", rendered)
        self.assertIn("<td>Beta</td>", rendered)

        # Reject empty title, missing colon, and empty key
        self.assertIsNone(self.report.convert_tree_kv_dataframe(":\n│ k: v\n"))
        self.assertIsNone(
            self.report.convert_tree_kv_dataframe("Title\n│ no colon here\n")
        )
        self.assertIsNone(self.report.convert_tree_kv_dataframe("Title\n│ : val\n"))

    def test_get_prereq_data_txt_and_empty(self):
        """Test get_prereq_data when prereq timestamp is absent or format is txt."""
        self.mock_db.get_last_prereq_ts.return_value = None
        self.assertEqual(self.report.get_prereq_data(), ([], "", []))

        self.mock_db.get_last_prereq_ts.return_value = "20231010123045"
        self.mock_db.report_prereq.return_value = [
            (20231010123045, 0, "Check passed", "✅")
        ]
        self.mock_db.report_debug.return_value = [("DMI|value\nfoo|bar", 6)]

        # debug=False skips prereq debug entries
        self.report.format = "txt"
        self.report.debug = False
        prereq, _t0, prereq_debug = self.report.get_prereq_data()
        self.assertEqual(prereq, [{"symbol": "✅", "text": "Check passed"}])
        self.assertEqual(prereq_debug, [])

        # debug=True with txt format leaves content as plain text
        self.report.debug = True
        _prereq, _t0, prereq_debug = self.report.get_prereq_data()
        self.assertEqual(prereq_debug, [{"data": "DMI|value\nfoo|bar"}])

    def test_power_rail_text_and_invalid_rows(self):
        """Test power rail formatting in text mode and skipping incomplete rail rows."""
        self.mock_db.report_cycle_data.return_value = "cycle info"
        self.mock_db.report_debug.return_value = [("plain debug line", 6)]
        self.mock_db.report_power_rails.return_value = [
            ("20231010120000", "SKIP_NONE", None, 100.0, 1.0),
            ("20231010120000", "VDDCR_SOC", 0.0, 1800000.0, 1.0),
        ]
        self.report.format = "txt"
        self.report.debug = True

        _cycles, debug = self.report.get_cycle_data()
        self.assertEqual(len(debug), 1)
        self.assertEqual(debug[0]["messages"][0], "plain debug line")
        self.assertIn("Power Rail Consumption", debug[0]["messages"][1])
        self.assertIn("VDDCR_SOC: 1.000W", debug[0]["messages"][1])
        self.assertNotIn("SKIP_NONE", debug[0]["messages"][1])
        self.assertIn("Total: 1.000W", debug[0]["messages"][1])

        # Empty power rails return empty string and omit summary entry
        self.mock_db.report_power_rails.return_value = [
            ("20231010120000", "ONLY_NONE", None, None, 1.0),
        ]
        self.assertEqual(self.report.format_power_rail_data("20231010120000", 10), "")
        _cycles, debug = self.report.get_cycle_data()
        self.assertEqual(debug[0]["messages"], ["plain debug line"])
