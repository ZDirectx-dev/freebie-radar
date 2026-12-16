import contextlib
import io
import json
import os
import runpy
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from freebie_radar.cli import main
from freebie_radar.core import load_resources


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = str(Path(self.tmp.name) / "freebies.json")

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def add_cloud(self, *extra):
        return self.run_cli(
            ["-c", self.config, "add", "My Cloud", "--category", "cloud",
             "--quota", "4 vCPU", "--expires-on", "2027-03-15", *extra]
        )

    def test_add_list_scan_report_touch_flow(self):
        code, out, _ = self.add_cloud("--idle-after-days", "14",
                                      "--last-used-on", "2026-12-10")
        self.assertEqual(code, 0)
        self.assertIn("已加入雷达", out)
        if os.name == "posix":
            self.assertEqual(
                stat.S_IMODE(Path(self.config).stat().st_mode), 0o600
            )

        code, out, _ = self.run_cli(
            ["-c", self.config, "list", "--today", "2026-12-16"]
        )
        self.assertEqual(code, 0)
        self.assertIn("My Cloud", out)
        self.assertIn("2026-12-24 闲置删除", out)

        code, out, _ = self.run_cli(
            ["--today", "2026-12-16", "-c", self.config, "scan"]
        )
        self.assertEqual(code, 0)
        self.assertIn("最近期限：2026-12-24 闲置删除（8 天后）", out)

        code, out, _ = self.run_cli(
            ["-c", self.config, "touch", "my cloud", "--today", "2026-12-16"]
        )
        self.assertEqual(code, 0)
        self.assertIn("闲置删除日为 2026-12-30", out)
        self.assertEqual(
            load_resources(self.config)[0].last_used_on.isoformat(), "2026-12-16"
        )

        report_path = str(Path(self.tmp.name) / "dashboard.html")
        code, out, _ = self.run_cli(
            ["-c", self.config, "report", "--format", "html",
             "--today", "2026-12-16", "-o", report_path]
        )
        self.assertEqual(code, 0)
        self.assertIn("报告已写入", out)
        self.assertIn("Freebie Radar", Path(report_path).read_text(encoding="utf-8"))
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(Path(report_path).stat().st_mode), 0o600)

    def test_config_and_today_on_both_sides(self):
        self.add_cloud()
        for argv in (
            ["-c", self.config, "--today", "2026-12-16", "scan"],
            ["scan", "-c", self.config, "--today", "2026-12-16"],
            ["--today", "2026-12-16", "scan", "-c", self.config],
            ["-c", self.config, "scan", "--today", "2026-12-16"],
        ):
            with self.subTest(argv=argv):
                code, out, err = self.run_cli(argv)
                self.assertEqual(code, 0, err)
                self.assertIn("My Cloud", out)

    def test_scan_critical_exit_code_2_and_today_avoids_time_bomb(self):
        self.run_cli(["-c", self.config, "add", "AI", "--expires-on", "2027-01-31",
                      "--used-percent", "99"])
        code, _, _ = self.run_cli(
            ["-c", self.config, "scan", "--today", "2026-12-16"]
        )
        self.assertEqual(code, 0)  # 固定基准日下不紧急
        code, out, _ = self.run_cli(
            ["-c", self.config, "scan", "--today", "2027-01-29"]
        )
        self.assertEqual(code, 2)
        self.assertIn("紧急", out)

    def test_report_to_stdout_markdown(self):
        self.add_cloud()
        code, out, _ = self.run_cli(
            ["-c", self.config, "report", "--today", "2026-12-16"]
        )
        self.assertEqual(code, 0)
        self.assertIn("# 📡 Freebie Radar · 2026-12-16", out)

    def test_touch_backfill_date(self):
        self.add_cloud("--idle-after-days", "14", "--last-used-on", "2026-12-01")
        code, out, _ = self.run_cli(
            ["-c", self.config, "touch", "My Cloud",
             "--date", "2026-12-14", "--today", "2026-12-16"]
        )
        self.assertEqual(code, 0)
        self.assertIn("2026-12-14", out)
        self.assertIn("闲置删除日为 2026-12-28", out)

    def test_touch_future_date_rejected(self):
        self.add_cloud()
        code, _, err = self.run_cli(
            ["-c", self.config, "touch", "My Cloud",
             "--date", "2027-01-01", "--today", "2026-12-16"]
        )
        self.assertEqual(code, 1)
        self.assertIn("不能晚于基准日", err)
        self.assertNotIn("Traceback", err)

    def test_touch_unknown_resource(self):
        self.add_cloud()
        code, _, err = self.run_cli(["-c", self.config, "touch", "Nope"])
        self.assertEqual(code, 1)
        self.assertIn("找不到资源", err)

    def test_add_duplicate_rejected(self):
        self.add_cloud()
        code, _, err = self.add_cloud()
        self.assertEqual(code, 1)
        self.assertIn("已存在", err)

    def test_add_invalid_values_no_traceback(self):
        for extra in (
            ["--used-percent", "150"],
            ["--used-percent", "nan"],
            ["--used-percent", "inf"],
            ["--url", "javascript:alert(1)"],
            ["--idle-after-days", "0"],
            ["--expires-on", "03/15/2027"],
        ):
            with self.subTest(extra=extra):
                code, _, err = self.run_cli(
                    ["-c", self.config, "add", "X", *extra]
                )
                self.assertEqual(code, 1)
                self.assertIn("错误：", err)
                self.assertNotIn("Traceback", err)

    def test_invalid_config_no_traceback_chinese_error(self):
        Path(self.config).write_text(
            json.dumps({"resources": ["oops"]}), encoding="utf-8"
        )
        code, _, err = self.run_cli(["-c", self.config, "scan"])
        self.assertEqual(code, 1)
        self.assertIn("resources[0]", err)
        self.assertNotIn("Traceback", err)
        self.assertNotIn("AttributeError", err)

    def test_missing_config_error(self):
        code, _, err = self.run_cli(["-c", self.config, "scan"])
        self.assertEqual(code, 1)
        self.assertIn("找不到配置文件", err)

    def test_add_creates_config_and_preserves_existing(self):
        self.add_cloud()
        code, _, _ = self.run_cli(["-c", self.config, "add", "Second"])
        self.assertEqual(code, 0)
        self.assertEqual(
            [r.name for r in load_resources(self.config)], ["My Cloud", "Second"]
        )

    def test_empty_list(self):
        Path(self.config).write_text('{"resources": []}', encoding="utf-8")
        code, out, _ = self.run_cli(["-c", self.config, "list"])
        self.assertEqual(code, 0)
        self.assertIn("还没有资源", out)
        code, out, _ = self.run_cli(["-c", self.config, "scan"])
        self.assertEqual(code, 0)
        self.assertIn("还没有资源", out)

    def test_version_flag(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as ctx:
            main(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("freebie-radar", out.getvalue())

    def test_module_entry_point(self):
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["freebie-radar", "--version"]), \
                contextlib.redirect_stdout(out), \
                self.assertRaises(SystemExit) as ctx:
            runpy.run_module("freebie_radar", run_name="__main__")
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("freebie-radar", out.getvalue())


if __name__ == "__main__":
    unittest.main()
