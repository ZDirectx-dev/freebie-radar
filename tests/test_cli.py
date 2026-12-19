import contextlib
import io
import json
import os
import runpy
import stat
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from freebie_radar import cli
from freebie_radar.cli import main
from freebie_radar.core import load_resources


class CliTestBase:
    config: str
    tmp: tempfile.TemporaryDirectory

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

class CliTests(CliTestBase, unittest.TestCase):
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

        with mock.patch.object(cli, "_real_today", return_value=date(2026, 12, 16)):
            code, out, _ = self.run_cli(["-c", self.config, "touch", "my cloud"])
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
        with mock.patch.object(cli, "_real_today", return_value=date(2026, 12, 16)):
            code, out, _ = self.run_cli(
                ["-c", self.config, "touch", "My Cloud", "--date", "2026-12-14"]
            )
        self.assertEqual(code, 0)
        self.assertIn("2026-12-14", out)
        self.assertIn("闲置删除日为 2026-12-28", out)

    def test_touch_future_date_rejected(self):
        self.add_cloud()
        with mock.patch.object(cli, "_real_today", return_value=date(2026, 12, 16)):
            code, _, err = self.run_cli(
                ["-c", self.config, "touch", "My Cloud", "--date", "2027-01-01"]
            )
        self.assertEqual(code, 1)
        self.assertIn("不能晚于今天", err)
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
        import importlib

        # 普通 import 走守卫假分支（不执行 main），runpy 走真分支
        importlib.import_module("freebie_radar.__main__")
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["freebie-radar", "--version"]), \
                contextlib.redirect_stdout(out), \
                self.assertRaises(SystemExit) as ctx:
            runpy.run_module("freebie_radar", run_name="__main__")
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("freebie-radar", out.getvalue())

    def test_cli_module_entry_point(self):
        # python -m freebie_radar.cli 入口守卫同样可达
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["freebie-radar", "--version"]), \
                contextlib.redirect_stdout(out), \
                self.assertRaises(SystemExit) as ctx:
            runpy.run_module("freebie_radar.cli", run_name="__main__")
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("freebie-radar", out.getvalue())



class ExitCodeAndTodaySemanticsTests(CliTestBase, unittest.TestCase):
    def run_cli_exit(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = main(argv)
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def test_argparse_errors_exit_1_chinese(self):
        cases = [
            ["-c", self.config, "add", "X", "--used-percent", "abc"],
            ["-c", self.config, "add", "X", "--idle-after-days", "abc"],
            ["scan", "--bogus"],
            [],
            ["-c", self.config, "report", "--format", "yaml"],
            ["-c"],
            ["scan", "--today", "2026-13-01"],
        ]
        for argv in cases:
            with self.subTest(argv=argv):
                code, _, err = self.run_cli_exit(argv)
                self.assertEqual(code, 1)
                self.assertIn("错误：", err)
                self.assertNotIn("Traceback", err)
                self.assertNotIn("invalid", err)
                self.assertNotIn("unrecognized", err)
                self.assertNotIn("required", err)

    def test_today_rejected_for_write_commands(self):
        self.add_cloud()
        for argv in (
            ["-c", self.config, "touch", "My Cloud", "--today", "2020-01-01"],
            ["--today", "2020-01-01", "-c", self.config, "add", "Other"],
            ["-c", self.config, "add", "Other", "--today", "2020-01-01"],
        ):
            with self.subTest(argv=argv):
                code, _, err = self.run_cli(argv)
                self.assertEqual(code, 1)
                self.assertIn("--today 只适用于只读命令", err)
        # 未落盘副作用
        self.assertIsNone(load_resources(self.config)[0].last_used_on)
        self.assertEqual(len(load_resources(self.config)), 1)

    def test_touch_uses_real_today_without_date(self):
        self.add_cloud("--idle-after-days", "14", "--last-used-on", "2026-12-10")
        with mock.patch.object(cli, "_real_today", return_value=date(2026, 12, 16)):
            code, out, _ = self.run_cli(["-c", self.config, "touch", "My Cloud"])
        self.assertEqual(code, 0)
        self.assertIn("2026-12-16", out)
        self.assertEqual(
            load_resources(self.config)[0].last_used_on, date(2026, 12, 16)
        )

    def test_touch_backwards_rejected_unless_force(self):
        self.add_cloud("--idle-after-days", "14", "--last-used-on", "2026-12-10")
        with mock.patch.object(cli, "_real_today", return_value=date(2026, 12, 16)):
            code, _, err = self.run_cli(
                ["-c", self.config, "touch", "My Cloud", "--date", "2026-01-01"]
            )
            self.assertEqual(code, 1)
            self.assertIn("倒退", err)
            self.assertIn("--force", err)
            self.assertEqual(
                load_resources(self.config)[0].last_used_on, date(2026, 12, 10)
            )
            code, out, _ = self.run_cli(
                ["-c", self.config, "touch", "My Cloud",
                 "--date", "2026-01-01", "--force"]
            )
            self.assertEqual(code, 0)
            self.assertEqual(
                load_resources(self.config)[0].last_used_on, date(2026, 1, 1)
            )

    def test_overflow_config_no_traceback(self):
        Path(self.config).write_text(
            '{"resources": [{"name": "A", "used_percent": 1' + "0" * 400 + "}]}",
            encoding="utf-8",
        )
        code, _, err = self.run_cli(["-c", self.config, "scan"])
        self.assertEqual(code, 1)
        self.assertIn("used_percent", err)
        self.assertNotIn("Traceback", err)

    def test_idle_overflow_config_no_traceback_all_read_commands(self):
        Path(self.config).write_text(
            json.dumps({"resources": [{
                "name": "A", "last_used_on": "9999-12-31", "idle_after_days": 1,
            }]}),
            encoding="utf-8",
        )
        for command in ("scan", "list", "report"):
            with self.subTest(command=command):
                code, _, err = self.run_cli(["-c", self.config, command])
                self.assertEqual(code, 1)
                self.assertNotIn("Traceback", err)

    def test_config_is_directory_and_non_utf8(self):
        code, _, err = self.run_cli(["-c", self.tmp.name, "scan"])
        self.assertEqual(code, 1)
        self.assertIn("目录", err)
        self.assertNotIn("Is a directory", err)
        Path(self.config).write_bytes(b"\xff\xfe")
        code, _, err = self.run_cli(["-c", self.config, "scan"])
        self.assertEqual(code, 1)
        self.assertIn("UTF-8", err)

    def test_report_output_missing_dir_names_target(self):
        self.add_cloud()
        target = str(Path(self.tmp.name) / "nope" / "r.html")
        code, _, err = self.run_cli(
            ["-c", self.config, "report", "--format", "html", "-o", target]
        )
        self.assertEqual(code, 1)
        self.assertIn(target, err)
        self.assertNotIn(".tmp", err)

    def test_list_empty_quota_no_double_space(self):
        self.run_cli(["-c", self.config, "add", "Bare"])
        code, out, _ = self.run_cli(["-c", self.config, "list"])
        self.assertEqual(code, 0)
        self.assertIn("- Bare [other]", out)
        self.assertNotIn("  ", out.strip())

    def test_concurrent_adds_do_not_lose_updates(self):
        import threading

        codes = []

        def add_one(index):
            code, _, _ = self.run_cli(
                ["-c", self.config, "add", f"R{index}"]
            )
            codes.append(code)

        threads = [threading.Thread(target=add_one, args=(i,)) for i in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertEqual(codes, [0] * 8)
        self.assertEqual(len(load_resources(self.config)), 8)

    def test_write_command_help_hides_today_read_help_shows_it(self):
        for command in ("add", "touch"):
            with self.subTest(command=command):
                out = io.StringIO()
                with contextlib.redirect_stdout(out), self.assertRaises(
                    SystemExit
                ) as ctx:
                    main([command, "--help"])
                self.assertEqual(ctx.exception.code, 0)
                self.assertNotIn("--today", out.getvalue())
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            main(["scan", "--help"])
        self.assertIn("--today", out.getvalue())

    def test_add_config_is_directory_leaves_no_lock(self):
        adir = Path(self.tmp.name) / "adir"
        adir.mkdir()
        code, _, err = self.run_cli(["-c", str(adir), "add", "X"])
        self.assertEqual(code, 1)
        self.assertIn("目录", err)
        self.assertFalse((Path(self.tmp.name) / "adir.lock").exists())

    def test_add_invalid_resource_leaves_no_lock(self):
        code, _, err = self.run_cli(
            ["-c", self.config, "add", "X", "--used-percent", "150"]
        )
        self.assertEqual(code, 1)
        self.assertIn("150", err)
        self.assertFalse(Path(self.config + ".lock").exists())

    def test_add_corrupt_config_leaves_no_lock(self):
        Path(self.config).write_text('{"not json', encoding="utf-8")
        code, _, err = self.run_cli(["-c", self.config, "add", "X"])
        self.assertEqual(code, 1)
        self.assertIn("JSON", err)
        self.assertFalse(Path(self.config + ".lock").exists())

    def test_touch_corrupt_config_leaves_no_lock(self):
        Path(self.config).write_text('{"not json', encoding="utf-8")
        code, _, err = self.run_cli(["-c", self.config, "touch", "X"])
        self.assertEqual(code, 1)
        self.assertIn("JSON", err)
        self.assertFalse(Path(self.config + ".lock").exists())

    def test_add_duplicate_and_touch_missing_leave_no_lock(self):
        Path(self.config).write_text(
            json.dumps({"resources": [{"name": "My Cloud"}]}),
            encoding="utf-8",
        )
        code, _, err = self.run_cli(["-c", self.config, "add", "my cloud"])
        self.assertEqual(code, 1)
        self.assertIn("已存在", err)
        code, _, err = self.run_cli(["-c", self.config, "touch", "Nope"])
        self.assertEqual(code, 1)
        self.assertIn("找不到资源", err)
        self.assertFalse(Path(self.config + ".lock").exists())

    def test_bad_date_format_chinese_error_exit_1(self):
        self.add_cloud()
        with self.assertRaises(SystemExit) as ctx, contextlib.redirect_stderr(
            io.StringIO()
        ) as err:
            main(["-c", self.config, "scan", "--today", "2026/12/16"])
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("YYYY-MM-DD", err.getvalue())

    def test_add_duplicate_appearing_after_precheck_rejected_in_lock(self):
        from freebie_radar.core import Resource

        # 模拟预检后、加锁前并发加入同名资源：锁内复检必须拒绝
        with mock.patch.object(
            cli,
            "_load_or_empty",
            side_effect=[[], [Resource(name="X")]],
        ):
            code, _, err = self.run_cli(["-c", self.config, "add", "X"])
        self.assertEqual(code, 1)
        self.assertIn("已存在", err)
        # 锁内复检才失败：锁文件已创建并按设计保留（删锁会引入竞态）
        self.assertTrue(Path(self.config + ".lock").exists())

    def test_touch_second_resource_without_idle_deadline(self):
        Path(self.config).write_text(
            json.dumps(
                {"resources": [{"name": "A"}, {"name": "B"}]}
            ),
            encoding="utf-8",
        )
        with mock.patch.object(cli, "_real_today", return_value=date(2026, 12, 16)):
            code, out, _ = self.run_cli(["-c", self.config, "touch", "B"])
        self.assertEqual(code, 0)
        self.assertIn("已记录真实使用：B", out)
        self.assertNotIn("闲置删除日", out)

    def test_file_not_found_with_filename_chinese_error(self):
        Path(self.config).write_text('{"resources": []}', encoding="utf-8")
        with mock.patch.object(
            cli,
            "load_resources",
            side_effect=FileNotFoundError(2, "gone", "gone.json"),
        ):
            code, _, err = self.run_cli(["-c", self.config, "scan"])
        self.assertEqual(code, 1)
        self.assertIn("找不到文件：gone.json", err)

    def test_lock_file_mode_0600_after_add(self):
        self.add_cloud()
        lock = Path(self.config + ".lock")
        self.assertTrue(lock.exists())
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(lock.stat().st_mode), 0o600)

    def test_argparse_translation_fallback_keeps_original(self):
        self.assertEqual(
            cli._translate_argparse_error("something entirely different"),
            "something entirely different",
        )

    def test_overflow_error_fallback_chinese_no_traceback(self):
        self.add_cloud()
        with mock.patch.object(
            cli, "assess_all", side_effect=OverflowError("boom")
        ):
            code, _, err = self.run_cli(["-c", self.config, "scan"])
        self.assertEqual(code, 1)
        self.assertIn("超出可处理范围", err)
        self.assertNotIn("Traceback", err)

    def test_version_fallback_when_not_installed(self):
        import importlib
        from importlib.metadata import PackageNotFoundError

        import freebie_radar

        with mock.patch(
            "importlib.metadata.version", side_effect=PackageNotFoundError
        ):
            reloaded = importlib.reload(freebie_radar)
            self.assertEqual(reloaded.__version__, "0.3.0")
        importlib.reload(freebie_radar)

    def test_newline_in_config_path_error_single_line(self):
        # CLI 层：目录作配置且路径含换行，stderr 只有一行错误、无伪造行
        folder = Path(self.tmp.name) / "c\n错误：伪造行.json"
        folder.mkdir()
        code, _, err = self.run_cli(["-c", str(folder), "scan"])
        self.assertEqual(code, 1)
        self.assertEqual(len(err.strip().splitlines()), 1)
        self.assertIn("c\\n错误：伪造行.json", err)
        # 找不到的配置文件路径含换行同样单行
        missing = str(Path(self.tmp.name) / "x\n错误：伪造行.json")
        code, _, err = self.run_cli(["-c", missing, "scan"])
        self.assertEqual(code, 1)
        self.assertEqual(len(err.strip().splitlines()), 1)
        # 正常多行输出不受净化影响
        self.add_cloud()
        code, out, _ = self.run_cli(["-c", self.config, "scan"])
        self.assertEqual(code, 0)
        self.assertGreater(len(out.strip().splitlines()), 1)

    def test_success_output_and_reports_sanitized(self):
        ctrl = "A\x1b[31mR\nED\u202e"
        code, out, _ = self.run_cli(
            ["-c", self.config, "add", ctrl, "--quota", "1\rTB", "--notes", "n\n伪造行"]
        )
        self.assertEqual(code, 0)
        self.assertNotIn("\x1b", out)
        self.assertNotIn("\r", out)
        self.assertIn("A\\x1b[31mR\\nED\\u202e", out)
        code, out, _ = self.run_cli(["-c", self.config, "list", "--today", "2026-12-16"])
        self.assertEqual(code, 0)
        self.assertNotIn("\x1b", out)
        self.assertNotIn("\r", out)
        target = str(Path(self.tmp.name) / "r.html")
        code, out, _ = self.run_cli(
            ["-c", self.config, "report", "--format", "html", "-o", target]
        )
        self.assertEqual(code, 0)
        self.assertIn("报告已写入", out)
        self.assertNotIn("\x1b", Path(target).read_text(encoding="utf-8"))
        code, out, _ = self.run_cli(["-c", self.config, "touch", ctrl])
        self.assertEqual(code, 0)
        self.assertNotIn("\x1b", out)
        self.assertNotIn("\r", out)

    def test_report_output_path_sanitized_in_success_message(self):
        self.add_cloud()
        weird = str(Path(self.tmp.name) / "r\n伪造\x1b.html")
        code, out, _ = self.run_cli(
            ["-c", self.config, "report", "--format", "markdown", "-o", weird]
        )
        self.assertEqual(code, 0)
        self.assertNotIn("\x1b", out)
        self.assertEqual(len(out.strip().splitlines()), 1)

class ScanJsonAndFilterTests(CliTestBase, unittest.TestCase):
    def write_config(self, resources):
        Path(self.config).write_text(
            json.dumps({"resources": resources}), encoding="utf-8"
        )

    def setUp(self):
        super().setUp()
        # 基准日 2026-12-19：Ok 正常、Watch 留意、Crit 已过期紧急
        self.write_config([
            {"name": "OkRes"},
            {"name": "WatchRes", "expires_on": "2027-02-01"},
            {"name": "CritRes", "expires_on": "2026-12-18"},
        ])

    def scan(self, *extra):
        return self.run_cli(
            ["-c", self.config, "scan", "--today", "2026-12-19", *extra]
        )

    def test_scan_json_structure_and_exit_2_on_critical(self):
        code, out, _ = self.scan("--json")
        self.assertEqual(code, 2)
        payload = json.loads(out)
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["generated_on"], "2026-12-19")
        self.assertEqual(payload["summary"]["total"], 3)
        self.assertEqual(payload["summary"]["critical"], 1)
        self.assertEqual(
            [r["name"] for r in payload["resources"]],
            ["CritRes", "WatchRes", "OkRes"],
        )

    def test_scan_json_no_critical_exit_0(self):
        self.write_config([{"name": "OkRes"}])
        code, out, _ = self.scan("--json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["summary"]["ok"], 1)

    def test_min_level_text_filters(self):
        code, out, _ = self.scan("--min-level", "warning")
        self.assertEqual(code, 2)
        self.assertIn("CritRes", out)
        self.assertNotIn("WatchRes", out)
        self.assertNotIn("OkRes", out)

    def test_min_level_empty_result_text_and_json(self):
        self.write_config([{"name": "OkRes"}, {"name": "WatchRes",
                            "expires_on": "2027-02-01"}])
        code, out, _ = self.scan("--min-level", "critical")
        self.assertEqual(code, 0)
        self.assertIn("没有达到 critical", out)
        code, out, _ = self.scan("--json", "--min-level", "critical")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["resources"], [])
        self.assertEqual(payload["summary"]["total"], 2)

    def test_min_level_invalid_value(self):
        # argparse 参数错误走 SystemExit(1)，与现有命令一致
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                self.assertRaises(SystemExit) as ctx:
            main(["-c", self.config, "scan", "--min-level", "urgent"])
        self.assertEqual(ctx.exception.code, 1)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("错误", err.getvalue())

    def test_empty_config_json(self):
        self.write_config([])
        code, out, _ = self.scan("--json")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["resources"], [])
        self.assertEqual(payload["summary"]["total"], 0)

    def test_broken_config_json_stdout_empty(self):
        Path(self.config).write_text('{"not json', encoding="utf-8")
        code, out, err = self.scan("--json")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("错误", err)

    def test_option_positions_equivalent(self):
        code1, out1, _ = self.run_cli(
            ["-c", self.config, "--today", "2026-12-19",
             "scan", "--json", "--min-level", "watch"])
        code2, out2, _ = self.run_cli(
            ["scan", "-c", self.config, "--today", "2026-12-19",
             "--json", "--min-level", "watch"])
        self.assertEqual((code1, out1), (code2, out2))
        self.assertEqual(
            [r["name"] for r in json.loads(out1)["resources"]],
            ["CritRes", "WatchRes"],
        )


class AddResetTests(CliTestBase, unittest.TestCase):
    def test_add_with_reset_fields(self):
        code, out, _ = self.run_cli([
            "-c", self.config, "add", "AI Credits", "--used-percent", "20",
            "--reset-every-days", "30", "--reset-anchor-on", "2026-12-01",
        ])
        self.assertEqual(code, 0)
        (item,) = load_resources(self.config)
        self.assertEqual(item.reset_every_days, 30)
        self.assertEqual(item.reset_anchor_on, date(2026, 12, 1))

    def test_list_shows_next_reset(self):
        Path(self.config).write_text(json.dumps({"resources": [{
            "name": "AI", "reset_every_days": 30,
            "reset_anchor_on": "2026-12-01"}]}), encoding="utf-8")
        code, out, _ = self.run_cli(
            ["-c", self.config, "list", "--today", "2026-12-19"])
        self.assertEqual(code, 0)
        self.assertIn("下次重置 2026-12-31", out)

    def test_add_reset_fields_must_pair(self):
        code, _, err = self.run_cli([
            "-c", self.config, "add", "AI", "--reset-every-days", "30",
        ])
        self.assertEqual(code, 1)
        self.assertIn("reset_anchor_on", err)


if __name__ == "__main__":
    unittest.main()
