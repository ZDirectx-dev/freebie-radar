import json
import math
import os
import stat
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from freebie_radar.core import (
    LEVEL_ORDER,
    Resource,
    assess,
    assess_all,
    atomic_write_text,
    filter_by_level,
    is_safe_url,
    level_summary,
    load_resources,
    save_resources,
)

TODAY = date(2026, 12, 16)


def make(**kwargs):
    kwargs.setdefault("name", "R")
    return Resource.from_dict(kwargs)


class ValidationTests(unittest.TestCase):
    def test_name_required_nonempty_string(self):
        for bad in ({}, {"name": "   "}, {"name": None}, {"name": 123}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                Resource.from_dict(bad)

    def test_text_fields_reject_null_and_non_string(self):
        for field in ("category", "quota", "url", "notes"):
            for value in (None, 42, ["x"]):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    make(**{field: value})

    def test_empty_category_rejected(self):
        with self.assertRaises(ValueError):
            make(category="  ")

    def test_unknown_field_rejected(self):
        with self.assertRaisesRegex(ValueError, "未知字段.*bogus"):
            make(bogus=1)

    def test_non_dict_rejected(self):
        with self.assertRaises(ValueError):
            Resource.from_dict("oops")

    def test_used_percent_validation(self):
        for bad in (-10, 150, "50", "nan", "inf", True, math.nan, math.inf, -math.inf):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                make(used_percent=bad)
        self.assertEqual(make(used_percent=0).used_percent, 0.0)
        self.assertEqual(make(used_percent=100).used_percent, 100.0)
        self.assertIsNone(make(used_percent=None).used_percent)

    def test_idle_after_days_validation(self):
        for bad in (0, -1, True, 1.5, "30", 10**9):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                make(idle_after_days=bad)
        self.assertEqual(make(idle_after_days=14).idle_after_days, 14)

    def test_date_validation_with_field_context(self):
        for field in ("expires_on", "idle_deadline", "last_used_on"):
            for bad in ("03/15/2027", "2027-02-30", "20270315", 20270315, ""):
                with self.subTest(field=field, bad=bad), self.assertRaisesRegex(
                    ValueError, field
                ):
                    make(**{field: bad})
        self.assertEqual(
            make(expires_on="2027-03-15").expires_on, date(2027, 3, 15)
        )

    def test_url_scheme_whitelist(self):
        for bad in (
            "javascript:alert(1)",
            "data:text/html,x",
            "ftp://example.com",
            "//example.com",
            "https://exa mple.com",
            "example.com",
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                make(url=bad)
        self.assertEqual(make(url="https://example.com/x").url, "https://example.com/x")
        self.assertTrue(is_safe_url("http://example.com"))
        self.assertFalse(is_safe_url("javascript:alert(1)"))

    def test_round_trip(self):
        item = make(
            category="cloud",
            quota="1 TB",
            used_percent=42,
            expires_on="2027-03-15",
            idle_after_days=14,
            last_used_on="2026-12-15",
            url="https://example.com",
            notes="备注",
        )
        self.assertEqual(Resource.from_dict(item.to_dict()), item)


class LoadSaveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "freebies.json"

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, payload):
        if isinstance(payload, str):
            self.path.write_text(payload, encoding="utf-8")
        else:
            self.path.write_text(json.dumps(payload), encoding="utf-8")

    def test_load_list_and_object_forms(self):
        self.write([{"name": "A"}])
        self.assertEqual([r.name for r in load_resources(self.path)], ["A"])
        self.write({"resources": [{"name": "B"}]})
        self.assertEqual([r.name for r in load_resources(self.path)], ["B"])

    def test_non_dict_item_error_has_index(self):
        self.write({"resources": [{"name": "A"}, "oops"]})
        with self.assertRaisesRegex(ValueError, r"resources\[1\]"):
            load_resources(self.path)

    def test_item_error_has_index_context(self):
        self.write({"resources": [{"name": "A", "used_percent": 150}]})
        with self.assertRaisesRegex(ValueError, r"第 1 个资源.*used_percent"):
            load_resources(self.path)

    def test_duplicate_names_case_insensitive(self):
        self.write({"resources": [{"name": "Cloud"}, {"name": "cloud"}]})
        with self.assertRaisesRegex(ValueError, "重复"):
            load_resources(self.path)

    def test_bad_top_level_shapes(self):
        for payload in ('{"foo": []}', '{"resources": {}}', '"text"', "42", "{not json"):
            with self.subTest(payload=payload):
                self.write(payload)
                with self.assertRaises(ValueError):
                    load_resources(self.path)

    def test_save_atomic_mode_and_no_temp_left(self):
        save_resources(self.path, [make(name="A")])
        self.assertEqual([r.name for r in load_resources(self.path)], ["A"])
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        leftovers = [p for p in Path(self.tmp.name).iterdir() if p != self.path]
        self.assertEqual(leftovers, [])
        save_resources(self.path, [make(name="B")])  # overwrite existing
        self.assertEqual([r.name for r in load_resources(self.path)], ["B"])

    def test_atomic_write_failure_keeps_original(self):
        self.path.write_text("original", encoding="utf-8")
        missing_dir_target = Path(self.tmp.name) / "nope" / "x.txt"
        with self.assertRaises(OSError):
            atomic_write_text(missing_dir_target, "new")
        self.assertEqual(self.path.read_text(encoding="utf-8"), "original")


class AssessTests(unittest.TestCase):
    def test_deadline_threshold_boundaries(self):
        cases = [
            (-1, 100), (0, 80), (3, 80), (4, 55), (14, 55), (15, 30),
            (45, 30), (46, 12), (90, 12), (91, 0),
        ]
        for offset, expected in cases:
            with self.subTest(offset=offset):
                item = make(expires_on=(TODAY + timedelta(days=offset)).isoformat())
                result = assess(item, TODAY)
                self.assertEqual(result.raw_score, expected)
                self.assertEqual(result.days_left, offset)
                self.assertEqual(result.next_deadline_kind, "expires")

    def test_used_percent_threshold_boundaries(self):
        cases = [(59.9, 0), (60, 12), (79.9, 12), (80, 28), (94.9, 28),
                 (95, 45), (100, 45)]
        for used, expected in cases:
            with self.subTest(used=used):
                self.assertEqual(assess(make(used_percent=used), TODAY).raw_score, expected)

    def test_idle_days_threshold_boundaries(self):
        cases = [(29, 0), (30, 12), (59, 12), (60, 25), (90, 25)]
        for idle, expected in cases:
            with self.subTest(idle=idle):
                item = make(last_used_on=(TODAY - timedelta(days=idle)).isoformat())
                self.assertEqual(assess(item, TODAY).raw_score, expected)

    def test_levels(self):
        self.assertEqual(assess(make(), TODAY).level, "ok")
        self.assertEqual(assess(make(used_percent=80), TODAY).level, "watch")
        self.assertEqual(
            assess(make(expires_on="2026-12-20"), TODAY).level, "warning"
        )
        self.assertEqual(
            assess(make(expires_on="2026-12-18", used_percent=96), TODAY).level,
            "critical",
        )

    def test_deadline_kind_distinguished_and_earliest_wins(self):
        item = make(expires_on="2027-06-01", idle_deadline="2027-01-10")
        result = assess(item, TODAY)
        self.assertEqual(result.next_deadline, date(2027, 1, 10))
        self.assertEqual(result.next_deadline_kind, "idle")
        self.assertIn("闲置删除", result.reasons[0])
        item2 = make(expires_on="2027-01-10", idle_deadline="2027-06-01")
        self.assertEqual(assess(item2, TODAY).next_deadline_kind, "expires")
        self.assertIn("到期", assess(item2, TODAY).reasons[0])

    def test_idle_after_days_linkage_and_touch_extends(self):
        item = make(idle_after_days=14, last_used_on="2026-12-10")
        self.assertEqual(item.effective_idle_deadline, date(2026, 12, 24))
        self.assertEqual(assess(item, TODAY).days_left, 8)
        touched = Resource.from_dict(
            {**item.to_dict(), "last_used_on": "2026-12-16"}
        )
        self.assertEqual(touched.effective_idle_deadline, date(2026, 12, 30))

    def test_effective_idle_deadline_takes_earliest(self):
        item = make(
            idle_deadline="2027-03-02",
            idle_after_days=90,
            last_used_on="2026-12-01",
        )
        self.assertEqual(item.effective_idle_deadline, date(2027, 3, 1))
        fixed_only = make(idle_deadline="2027-03-02", idle_after_days=90)
        self.assertEqual(fixed_only.effective_idle_deadline, date(2027, 3, 2))

    def test_idle_after_days_without_last_used_warns(self):
        result = assess(make(idle_after_days=14), TODAY)
        self.assertGreater(result.score, 0)
        self.assertIn("未记录上次使用日期", result.reasons[0])

    def test_future_last_used_warns(self):
        result = assess(make(last_used_on="2030-01-01"), TODAY)
        self.assertEqual(result.level, "watch")
        self.assertIn("未来", result.reasons[0])

    def test_raw_score_preserves_sort_distinction(self):
        merely_expired = make(name="A", expires_on="2026-12-01")
        much_worse = make(
            name="B",
            expires_on="2026-12-01",
            used_percent=99,
            last_used_on="2026-01-01",
        )
        assessed = assess_all([merely_expired, much_worse], TODAY)
        self.assertEqual([a.resource.name for a in assessed], ["B", "A"])
        self.assertEqual(assessed[0].score, 100)
        self.assertGreater(assessed[0].raw_score, 100)
        self.assertEqual(assessed[1].raw_score, 100)

    def test_healthy_is_ok(self):
        result = assess(make(used_percent=10), TODAY)
        self.assertEqual((result.level, result.score), ("ok", 0))
        self.assertIsNone(result.next_deadline)



class OverflowAndUrlHardeningTests(unittest.TestCase):
    def test_huge_int_used_percent_no_overflow(self):
        with self.assertRaisesRegex(ValueError, "used_percent"):
            make(used_percent=10**400)
        with self.assertRaisesRegex(ValueError, "used_percent"):
            make(used_percent=-(10**400))

    def test_huge_int_in_config_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.json"
            path.write_text(
                '{"resources": [{"name": "A", "used_percent": 1' + "0" * 400 + "}]}",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "used_percent"):
                load_resources(path)

    def test_idle_deadline_date_overflow(self):
        with self.assertRaisesRegex(ValueError, "超出日期范围"):
            make(last_used_on="9999-12-31", idle_after_days=1)
        direct = Resource(
            name="X", last_used_on=date(9999, 12, 31), idle_after_days=1
        )
        with self.assertRaisesRegex(ValueError, "超出日期范围"):
            _ = direct.effective_idle_deadline
        with self.assertRaises(ValueError):
            assess(direct, TODAY)

    def test_url_embedded_credentials_rejected(self):
        for bad in (
            "https://user:pass@example.com/",
            "https://user@example.com/",
            "http://[::1]:abc/x",
            "https://example.com:99999/x",
            "https://exa\u202emple.com",
            "https://example.com/\u200bx",
            "http://[::1/x",
        ):
            with self.subTest(bad=bad):
                self.assertFalse(is_safe_url(bad))
                with self.assertRaises(ValueError):
                    make(url=bad)
        self.assertTrue(is_safe_url("https://example.com:8443/x?y=1"))
        self.assertTrue(is_safe_url("http://[::1]:8080/x"))

    def test_url_private_use_and_unassigned_codepoints_allowed(self):
        # Co（私有使用区）与 Cn（未分配）不拒绝，只有 Cc/Cf/Cs 控制类拒绝
        self.assertTrue(is_safe_url("https://example.com/\ue000"))
        self.assertTrue(is_safe_url("https://example.com/\u0378"))
        self.assertFalse(is_safe_url("https://example.com/\u0007"))  # Cc
        self.assertFalse(is_safe_url("https://example.com/\ud800"))  # Cs

    def test_non_string_key_chinese_error_not_type_error(self):
        with self.assertRaisesRegex(ValueError, "未知字段"):
            Resource.from_dict({1: "x", "name": "A"})
        with self.assertRaisesRegex(ValueError, "未知字段"):
            Resource.from_dict({(1, 2): "x", "name": "A"})

    def test_used_percent_int_error_includes_actual_value(self):
        with self.assertRaisesRegex(ValueError, "实际是 150"):
            make(used_percent=150)
        with self.assertRaisesRegex(ValueError, "实际是 -10"):
            make(used_percent=-10)


class LoadHardeningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "freebies.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_duplicate_json_keys_rejected(self):
        self.path.write_text(
            '{"resources": [{"name": "A", "name": "B"}]}', encoding="utf-8"
        )
        with self.assertRaisesRegex(ValueError, "重复键"):
            load_resources(self.path)
        self.path.write_text(
            '{"resources": [], "resources": []}', encoding="utf-8"
        )
        with self.assertRaisesRegex(ValueError, "重复键"):
            load_resources(self.path)

    def test_config_path_is_directory_chinese_error(self):
        with self.assertRaisesRegex(ValueError, "目录"):
            load_resources(self.tmp.name)

    def test_non_utf8_config_chinese_error(self):
        self.path.write_bytes(b"\xff\xfe{bad")
        with self.assertRaisesRegex(ValueError, "UTF-8"):
            load_resources(self.path)

    def test_atomic_write_replace_failure_cleans_temp_and_names_target(self):
        from unittest import mock

        target = Path(self.tmp.name) / "out.html"
        target.write_text("original", encoding="utf-8")
        with mock.patch(
            "freebie_radar.core.os.replace", side_effect=OSError(13, "denied")
        ), self.assertRaises(OSError) as ctx:
            atomic_write_text(target, "new")
        message = str(ctx.exception)
        self.assertIn(str(target), message)
        self.assertNotIn(".tmp", message)
        self.assertEqual(target.read_text(encoding="utf-8"), "original")
        leftovers = [p.name for p in Path(self.tmp.name).iterdir() if p != target]
        self.assertEqual(leftovers, [])

    def test_atomic_write_missing_dir_names_target(self):
        target = Path(self.tmp.name) / "nope" / "r.html"
        with self.assertRaises(OSError) as ctx:
            atomic_write_text(target, "new")
        self.assertIn(str(target), str(ctx.exception))
        self.assertNotIn(".tmp", str(ctx.exception))

    def test_load_missing_resources_key_and_hostless_url(self):
        self.path.write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "缺少 resources"):
            load_resources(self.path)
        self.assertFalse(is_safe_url("https:///path-only"))

    def test_assessment_raw_score_defaults_to_score(self):
        from freebie_radar.core import Assessment

        item = Assessment(
            resource=Resource(name="R"),
            score=42,
            level="watch",
            reasons=("x",),
            next_deadline=None,
            days_left=None,
        )
        self.assertEqual(item.raw_score, 42)

    def test_atomic_write_dir_fsync_failure_ignored(self):
        import os as real_os
        from unittest import mock

        target = Path(self.tmp.name) / "out.html"
        real_open = real_os.open

        def flaky_open(path, flags, *args, **kwargs):
            if flags == real_os.O_RDONLY:  # 只让目录 fsync 的 open 失败
                raise OSError(5, "io error")
            return real_open(path, flags, *args, **kwargs)

        with mock.patch("freebie_radar.core.os.open", side_effect=flaky_open):
            atomic_write_text(target, "new")
        self.assertEqual(target.read_text(encoding="utf-8"), "new")

    def test_atomic_write_interrupt_cleans_temp_and_propagates(self):
        from unittest import mock

        target = Path(self.tmp.name) / "out.html"
        target.write_text("original", encoding="utf-8")
        with mock.patch(
            "freebie_radar.core.os.replace", side_effect=KeyboardInterrupt
        ), self.assertRaises(KeyboardInterrupt):
            atomic_write_text(target, "new")
        self.assertEqual(target.read_text(encoding="utf-8"), "original")
        leftovers = [p.name for p in Path(self.tmp.name).iterdir() if p != target]
        self.assertEqual(leftovers, [])


class ConfigLockTests(unittest.TestCase):
    def test_lock_blocks_second_holder_until_released(self):
        import threading

        from freebie_radar.core import config_lock

        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "freebies.json"
            entered = threading.Event()

            def contender():
                with config_lock(config):
                    entered.set()

            with config_lock(config):
                thread = threading.Thread(target=contender)
                thread.start()
                self.assertFalse(entered.wait(0.3))
            thread.join(timeout=5)
            self.assertTrue(entered.is_set())

    def test_lock_degrades_without_fcntl(self):
        from unittest import mock

        from freebie_radar import core

        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "freebies.json"
            with mock.patch.object(core, "fcntl", None), core.config_lock(config):
                pass
            self.assertFalse((Path(tmp) / "freebies.json.lock").exists())

    def test_lock_directory_config_leaves_no_lock_file(self):
        from freebie_radar.core import config_lock

        with tempfile.TemporaryDirectory() as tmp:
            adir = Path(tmp) / "adir"
            adir.mkdir()
            with self.assertRaisesRegex(ValueError, "目录"), config_lock(adir):
                pass
            self.assertFalse((Path(tmp) / "adir.lock").exists())

    def test_lock_file_mode_0600(self):
        import os
        import stat

        from freebie_radar.core import config_lock

        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "freebies.json"
            lock = Path(tmp) / "freebies.json.lock"
            lock.touch(mode=0o644)  # 旧锁文件权限也应被统一
            with config_lock(config):
                pass
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(lock.stat().st_mode), 0o600)

    def test_lock_missing_dir_names_config(self):
        import errno

        from freebie_radar.core import config_lock

        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "nope" / "freebies.json"
            with self.assertRaises(OSError) as ctx, config_lock(config):
                pass
            self.assertIn(str(config), str(ctx.exception))
            self.assertEqual(ctx.exception.errno, errno.ENOENT)
            self.assertNotIn("[Errno None]", str(ctx.exception))

    def test_lock_fchmod_failure_closes_fd_and_removes_new_lock(self):
        import os
        from unittest import mock

        from freebie_radar.core import config_lock

        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "freebies.json"
            lock = Path(tmp) / "freebies.json.lock"
            closed = []
            real_close = os.close

            def tracking_close(fd):
                closed.append(fd)
                real_close(fd)

            with mock.patch(
                "freebie_radar.core.os.fchmod",
                side_effect=PermissionError(13, "denied"),
            ), mock.patch(
                "freebie_radar.core.os.close", side_effect=tracking_close
            ), self.assertRaises(OSError) as ctx, config_lock(config):
                pass
            self.assertEqual(len(closed), 1)  # fd 已关闭，不泄漏
            self.assertFalse(lock.exists())  # 本次新建的锁文件已清理
            self.assertIn(str(lock), str(ctx.exception))

    def test_lock_fchmod_failure_keeps_preexisting_lock(self):
        from unittest import mock

        from freebie_radar.core import config_lock

        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "freebies.json"
            lock = Path(tmp) / "freebies.json.lock"
            lock.write_text("keep", encoding="utf-8")
            with mock.patch(
                "freebie_radar.core.os.fchmod",
                side_effect=PermissionError(13, "denied"),
            ), self.assertRaises(OSError), config_lock(config):
                pass
            # 他人已有的锁文件不能删，内容原样保留
            self.assertEqual(lock.read_text(encoding="utf-8"), "keep")

    def test_lock_path_is_directory_error_names_lock(self):
        import errno

        from freebie_radar.core import config_lock

        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "freebies.json"
            lock = Path(tmp) / "freebies.json.lock"
            lock.mkdir()
            with self.assertRaises(OSError) as ctx, config_lock(config):
                pass
            self.assertIn(str(lock), str(ctx.exception))
            self.assertEqual(ctx.exception.errno, errno.EISDIR)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "需要 mkfifo")
    def test_lock_path_is_fifo_errno_fallback_no_errno_none(self):
        import errno

        from freebie_radar.core import config_lock

        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "freebies.json"
            lock = Path(tmp) / "freebies.json.lock"
            os.mkfifo(lock)
            with self.assertRaises(OSError) as ctx, config_lock(config):
                pass
            # fdopen 对 FIFO 抛的 OSError 无 errno，须兜底而非 [Errno None]
            self.assertEqual(ctx.exception.errno, errno.EIO)
            self.assertNotIn("[Errno None]", str(ctx.exception))
            self.assertIn("无法创建锁文件", str(ctx.exception))
            self.assertTrue(lock.exists())  # 他人已有的 FIFO 不能删

    def test_lock_non_oserror_closes_fd_and_removes_new_lock(self):
        from unittest import mock

        from freebie_radar.core import config_lock

        for exc_type in (KeyboardInterrupt, RuntimeError, TypeError):
            with self.subTest(exc_type=exc_type.__name__), \
                    tempfile.TemporaryDirectory() as tmp:
                config = Path(tmp) / "freebies.json"
                lock = Path(tmp) / "freebies.json.lock"
                closed = []
                real_close = os.close

                def tracking_close(fd, _closed=closed, _real=real_close):
                    _closed.append(fd)
                    _real(fd)

                with mock.patch(
                    "freebie_radar.core.os.fchmod", side_effect=exc_type("boom")
                ), mock.patch(
                    "freebie_radar.core.os.close", side_effect=tracking_close
                ), self.assertRaises(exc_type), config_lock(config):
                    pass
                self.assertEqual(len(closed), 1)  # 非 OSError 也不泄漏 fd
                self.assertFalse(lock.exists())  # 本次新建的锁已清理
        # 已有锁遇非 OSError：fd 关闭、锁文件原样保留
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "freebies.json"
            lock = Path(tmp) / "freebies.json.lock"
            lock.write_text("keep", encoding="utf-8")
            with mock.patch(
                "freebie_radar.core.os.fchmod", side_effect=RuntimeError("boom")
            ), self.assertRaises(RuntimeError), config_lock(config):
                pass
            self.assertEqual(lock.read_text(encoding="utf-8"), "keep")

    def test_lock_unlink_failure_does_not_mask_original_error(self):
        from unittest import mock

        from freebie_radar.core import config_lock

        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "freebies.json"
            lock = Path(tmp) / "freebies.json.lock"
            with mock.patch(
                "freebie_radar.core.os.fchmod",
                side_effect=PermissionError(13, "denied"),
            ), mock.patch(
                "freebie_radar.core.os.unlink",
                side_effect=OSError(13, "cannot unlink"),
            ), self.assertRaises(OSError) as ctx, config_lock(config):
                pass
            # 清理失败不能掩盖原异常，锁残留是已知代价
            self.assertIn("无法创建锁文件", str(ctx.exception))
            self.assertIn("denied", str(ctx.exception))
            self.assertTrue(lock.exists())

    def test_lock_flock_failure_chinese_error(self):
        from unittest import mock

        from freebie_radar.core import config_lock

        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "freebies.json"
            lock = Path(tmp) / "freebies.json.lock"
            with mock.patch(
                "freebie_radar.core.fcntl.flock",
                side_effect=OSError(11, "locked"),
            ), self.assertRaises(OSError) as ctx, config_lock(config):
                pass
            self.assertIn("无法获取文件锁", str(ctx.exception))
            self.assertIn(str(lock), str(ctx.exception))
            self.assertEqual(ctx.exception.errno, 11)

    def test_lock_unlock_failure_ignored(self):
        from unittest import mock

        from freebie_radar.core import config_lock

        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "freebies.json"
            with mock.patch(
                "freebie_radar.core.fcntl.flock",
                side_effect=[None, OSError(11, "unlock failed")],
            ), config_lock(config):
                pass  # 解锁失败不抛错，关闭 handle 也会释放锁

    def test_lock_dangling_symlink_error_names_target(self):
        import errno

        from freebie_radar.core import config_lock

        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "freebies.json"
            lock = Path(tmp) / "freebies.json.lock"
            missing = Path(tmp) / "gone" / "real.lock"
            try:
                lock.symlink_to(missing)
            except (OSError, NotImplementedError):
                self.skipTest("平台不支持 symlink")
            with self.assertRaises(OSError) as ctx, config_lock(config):
                pass
            self.assertEqual(ctx.exception.errno, errno.ENOENT)
            self.assertIn(str(lock), str(ctx.exception))
            self.assertIn(str(missing), str(ctx.exception))  # 指出真实目标
            self.assertTrue(lock.is_symlink())  # 他人已有的 symlink 不能删

    def test_lock_cleanup_keyboard_interrupt_does_not_mask_original(self):
        from unittest import mock

        from freebie_radar.core import config_lock

        # unlink 清理阶段抛 KeyboardInterrupt：原 PermissionError 保留
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "freebies.json"
            lock = Path(tmp) / "freebies.json.lock"
            with mock.patch(
                "freebie_radar.core.os.fchmod",
                side_effect=PermissionError(13, "denied"),
            ), mock.patch(
                "freebie_radar.core.os.unlink",
                side_effect=KeyboardInterrupt("cleanup"),
            ), self.assertRaises(OSError) as ctx, config_lock(config):
                pass
            self.assertIn("denied", str(ctx.exception))
            self.assertTrue(lock.exists())  # 清理被中断，锁残留是已知代价
        # close 清理阶段抛 KeyboardInterrupt：原异常保留，fd 由测试收尾关闭
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "freebies.json"
            captured = []

            def deny(fd, _mode):
                captured.append(fd)
                raise PermissionError(13, "denied")

            try:
                with mock.patch(
                    "freebie_radar.core.os.fchmod", side_effect=deny
                ), mock.patch(
                    "freebie_radar.core.os.close",
                    side_effect=KeyboardInterrupt("cleanup"),
                ), self.assertRaises(OSError) as ctx, config_lock(config):
                    pass
            finally:
                for fd in captured:
                    os.close(fd)
            self.assertIn("denied", str(ctx.exception))

    def test_lock_readlink_failure_does_not_mask_original(self):
        import errno
        from unittest import mock

        from freebie_radar.core import config_lock

        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "freebies.json"
            lock = Path(tmp) / "freebies.json.lock"
            try:
                lock.symlink_to(Path(tmp) / "gone" / "real.lock")
            except (OSError, NotImplementedError):
                self.skipTest("平台不支持 symlink")
            with mock.patch(
                "freebie_radar.core.os.readlink",
                side_effect=RuntimeError("readlink boom"),
            ), self.assertRaises(OSError) as ctx, config_lock(config):
                pass
            # readlink 抛非 OSError 只放弃 symlink 提示，不掩盖原异常
            self.assertEqual(ctx.exception.errno, errno.ENOENT)
            self.assertIn("无法创建锁文件", str(ctx.exception))
            self.assertTrue(lock.is_symlink())

    def test_lock_relative_symlink_error_shows_absolute_target(self):
        from freebie_radar.core import config_lock

        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "freebies.json"
            lock = Path(tmp) / "freebies.json.lock"
            try:
                lock.symlink_to("gone/real.lock")  # 相对目标
            except (OSError, NotImplementedError):
                self.skipTest("平台不支持 symlink")
            with self.assertRaises(OSError) as ctx, config_lock(config):
                pass
            message = str(ctx.exception)
            self.assertIn("gone/real.lock", message)  # 原始相对目标
            # 同时给出相对于锁文件所在目录解析出的绝对路径
            self.assertIn(os.path.realpath(lock), message)
            self.assertTrue(os.path.isabs(os.path.realpath(lock)))

    def test_lock_errno_zero_preserved_and_none_falls_back(self):
        import errno
        from unittest import mock

        from freebie_radar.core import config_lock

        # errno=0 是明确值，原样保留，不改写成 EIO
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "freebies.json"
            with mock.patch(
                "freebie_radar.core.os.fchmod",
                side_effect=OSError(0, "zero errno"),
            ), self.assertRaises(OSError) as ctx, config_lock(config):
                pass
            self.assertEqual(ctx.exception.errno, 0)
            self.assertIn("[Errno 0]", str(ctx.exception))
        # flock 抛无 errno 的 OSError 时兜底 EIO，不出现 [Errno None]
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "freebies.json"
            with mock.patch(
                "freebie_radar.core.fcntl.flock",
                side_effect=OSError("locked"),
            ), self.assertRaises(OSError) as ctx, config_lock(config):
                pass
            self.assertEqual(ctx.exception.errno, errno.EIO)
            self.assertNotIn("[Errno None]", str(ctx.exception))

    def test_lock_realpath_failure_keeps_original_target_hint(self):
        from unittest import mock

        from freebie_radar.core import config_lock

        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "freebies.json"
            lock = Path(tmp) / "freebies.json.lock"
            try:
                lock.symlink_to("relative-target.lock")
            except (OSError, NotImplementedError):
                self.skipTest("平台不支持 symlink")
            with mock.patch(
                "freebie_radar.core.os.path.realpath",
                side_effect=RuntimeError("realpath boom"),
            ), self.assertRaises(OSError) as ctx, config_lock(config):
                pass
            message = str(ctx.exception)
            # realpath 失败只放弃绝对路径，原始目标提示仍保留
            self.assertIn("指向 relative-target.lock", message)
            self.assertNotIn("解析为绝对路径", message)
            self.assertTrue(lock.is_symlink())

    def test_lock_symlink_target_newline_sanitized(self):
        from freebie_radar.core import config_lock

        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "freebies.json"
            lock = Path(tmp) / "freebies.json.lock"
            try:
                lock.symlink_to("gone\n错误：伪造行.lock")
            except (OSError, NotImplementedError):
                self.skipTest("平台不支持 symlink")
            with self.assertRaises(OSError) as ctx, config_lock(config):
                pass
            message = str(ctx.exception)
            # 目标里的换行被转义，错误文案保持单行、无注入
            self.assertNotIn("\n", message)
            self.assertIn("gone\\n错误：伪造行.lock", message)

    def test_lock_empty_detail_placeholder_and_string_errno(self):
        import errno
        from unittest import mock

        from freebie_radar.core import config_lock

        # OSError() 无 errno 无 strerror：占位「未知原因」，无空括号
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "freebies.json"
            with mock.patch(
                "freebie_radar.core.os.fchmod", side_effect=OSError()
            ), self.assertRaises(OSError) as ctx, config_lock(config):
                pass
            self.assertEqual(ctx.exception.errno, errno.EIO)
            self.assertIn("（未知原因）", str(ctx.exception))
            self.assertNotIn("（ ）", str(ctx.exception))
        # errno=0 且 strerror 为空：errno 保留，细节同样占位
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "freebies.json"
            with mock.patch(
                "freebie_radar.core.os.fchmod", side_effect=OSError(0, "")
            ), self.assertRaises(OSError) as ctx, config_lock(config):
                pass
            self.assertEqual(ctx.exception.errno, 0)
            self.assertIn("（未知原因）", str(ctx.exception))
        # 字符串 errno 兜底 EIO，不打印 [Errno weird]
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "freebies.json"
            with mock.patch(
                "freebie_radar.core.os.fchmod",
                side_effect=OSError("weird", "msg"),
            ), self.assertRaises(OSError) as ctx, config_lock(config):
                pass
            self.assertEqual(ctx.exception.errno, errno.EIO)
            self.assertNotIn("[Errno weird]", str(ctx.exception))
            self.assertIn("（msg）", str(ctx.exception))

    def test_error_detail_newline_in_strerror_sanitized(self):
        from unittest import mock

        from freebie_radar.core import atomic_write_text

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "out.html"
            with mock.patch(
                "freebie_radar.core.os.replace",
                side_effect=OSError(28, "disk full\n错误：伪造行"),
            ), self.assertRaises(OSError) as ctx:
                atomic_write_text(target, "new")
            message = str(ctx.exception)
            self.assertNotIn("\n", message)
            self.assertIn("disk full\\n错误：伪造行", message)

    def test_newline_in_filename_error_paths_single_line(self):
        # 文件名含换行（Unix 合法）：三处路径错误都保持单行、无伪造行
        from unittest import mock

        from freebie_radar.core import config_lock

        with tempfile.TemporaryDirectory() as tmp:
            # config_lock：锁路径含换行
            config = Path(tmp) / "c\n错误：伪造行.json"
            with mock.patch(
                "freebie_radar.core.os.fchmod",
                side_effect=PermissionError(13, "denied"),
            ), self.assertRaises(OSError) as ctx, config_lock(config):
                pass
            message = str(ctx.exception)
            self.assertNotIn("\n", message)
            self.assertIn("c\\n错误：伪造行.json.lock", message)
            # atomic_write_text：目标路径含换行
            target = Path(tmp) / "out\n错误：伪造行.html"
            with mock.patch(
                "freebie_radar.core.os.replace",
                side_effect=OSError(28, "disk full"),
            ), self.assertRaises(OSError) as ctx:
                atomic_write_text(target, "new")
            message = str(ctx.exception)
            self.assertNotIn("\n", message)
            self.assertIn("out\\n错误：伪造行.html", message)
            # load_resources / config_lock：目录路径含换行
            folder = Path(tmp) / "c\n错误：伪造行.json"
            folder.mkdir()
            with self.assertRaises(ValueError) as ctx:
                load_resources(folder)
            self.assertNotIn("\n", str(ctx.exception))
            self.assertIn("c\\n错误：伪造行.json", str(ctx.exception))
            with self.assertRaises(ValueError) as ctx, config_lock(folder):
                pass
            self.assertNotIn("\n", str(ctx.exception))

    def test_sanitize_inline_categories_aligned_with_is_safe_url(self):
        from freebie_radar.core import _sanitize_inline

        # Cc/Cf/Cs 与行分隔符转义；Co 私有区、Cn 未分配与 is_safe_url
        # 一致原样保留
        self.assertEqual(_sanitize_inline("a\nb\u202ec\ud800d"), "a\\nb\\u202ec\\ud800d")
        self.assertEqual(_sanitize_inline("a\u2028b\u2029c"), "a\\u2028b\\u2029c")
        self.assertEqual(_sanitize_inline("a\ue000b\u0378c"), "a\ue000b\u0378c")

    def test_sanitize_inline_public_api_and_idempotence(self):
        from freebie_radar.core import _sanitize_inline, sanitize_inline

        # 公开 API 与兼容别名指向同一实现，避免跨模块私有 import
        self.assertIs(_sanitize_inline, sanitize_inline)
        raw = "a\nb\u2028c\u2029d\u202ee\ud800f\x1bg\ue000h"
        once = sanitize_inline(raw)
        self.assertEqual(sanitize_inline(once), once)
        self.assertNotIn("\x1b", once)
        self.assertIn("\ue000", once)

class LevelFilterTests(unittest.TestCase):
    def _items(self):
        today = date(2026, 12, 19)
        resources = [
            Resource(name="ok-one"),
            Resource(name="watch-one", expires_on=date(2027, 2, 1)),
            Resource(name="crit-one", expires_on=date(2026, 12, 18)),
        ]
        return assess_all(resources, today)

    def test_level_order(self):
        self.assertEqual(LEVEL_ORDER, ("ok", "watch", "warning", "critical"))

    def test_filter_keeps_at_or_above(self):
        names = [i.resource.name for i in filter_by_level(self._items(), "watch")]
        self.assertEqual(names, ["crit-one", "watch-one"])

    def test_filter_ok_keeps_all(self):
        self.assertEqual(len(filter_by_level(self._items(), "ok")), 3)

    def test_filter_rejects_unknown_level(self):
        with self.assertRaises(ValueError):
            filter_by_level(self._items(), "urgent")

    def test_summary_counts_all(self):
        self.assertEqual(
            level_summary(self._items()),
            {"total": 3, "critical": 1, "warning": 0, "watch": 1, "ok": 1},
        )

    def test_summary_empty(self):
        self.assertEqual(
            level_summary([]),
            {"total": 0, "critical": 0, "warning": 0, "watch": 0, "ok": 0},
        )


class ResetCycleTests(unittest.TestCase):
    def res(self, **kw):
        kw.setdefault("name", "R")
        return Resource.from_dict(kw)

    def test_next_reset_anchor_today_is_full_cycle(self):
        r = self.res(reset_every_days=30, reset_anchor_on="2026-12-19")
        self.assertEqual(r.next_reset_on(date(2026, 12, 19)), date(2027, 1, 18))

    def test_next_reset_anchor_yesterday(self):
        r = self.res(reset_every_days=30, reset_anchor_on="2026-12-18")
        self.assertEqual(r.next_reset_on(date(2026, 12, 19)), date(2027, 1, 17))

    def test_next_reset_anchor_future_is_anchor(self):
        r = self.res(reset_every_days=30, reset_anchor_on="2027-01-01")
        self.assertEqual(r.next_reset_on(date(2026, 12, 19)), date(2027, 1, 1))

    def test_next_reset_exact_multiple_and_leap(self):
        r = self.res(reset_every_days=7, reset_anchor_on="2024-02-22")
        # 2024 闰年：2/22 +7 = 2/29，+14 = 3/7
        self.assertEqual(r.next_reset_on(date(2024, 2, 29)), date(2024, 3, 7))
        self.assertEqual(r.next_reset_on(date(2024, 2, 28)), date(2024, 2, 29))

    def test_next_reset_daily(self):
        r = self.res(reset_every_days=1, reset_anchor_on="2026-12-01")
        self.assertEqual(r.next_reset_on(date(2026, 12, 19)), date(2026, 12, 20))

    def test_no_reset_config_returns_none(self):
        self.assertIsNone(self.res().next_reset_on(date(2026, 12, 19)))

    def test_fields_must_be_paired(self):
        with self.assertRaises(ValueError):
            self.res(reset_every_days=30)
        with self.assertRaises(ValueError):
            self.res(reset_anchor_on="2026-12-01")

    def test_invalid_reset_values(self):
        for bad in (0, -1, 36501, True, "30", 1.5):
            with self.assertRaises(ValueError, msg=repr(bad)):
                self.res(reset_every_days=bad, reset_anchor_on="2026-12-01")
        with self.assertRaises(ValueError):
            self.res(reset_every_days=30, reset_anchor_on="2026/12/01")

    def test_round_trip(self):
        r = self.res(reset_every_days=30, reset_anchor_on="2026-12-01")
        self.assertEqual(Resource.from_dict(r.to_dict()), r)
        self.assertIsNone(self.res().to_dict()["reset_every_days"])

    def test_overflow_rejected_at_load(self):
        with self.assertRaises(ValueError):
            self.res(reset_every_days=36500, reset_anchor_on="9999-12-31")


class WasteScoreTests(unittest.TestCase):
    TODAY = date(2026, 12, 19)

    def assess_reset(self, days_left, used, **kw):
        # 锚点 = 今天 - (30 - days_left)，周期 30 天
        anchor = self.TODAY - timedelta(days=30 - days_left)
        data = {"name": "R", "reset_every_days": 30,
                "reset_anchor_on": anchor.isoformat(), **kw}
        if used is not None:
            data["used_percent"] = used
        return assess(Resource.from_dict(data), self.TODAY)

    def test_tiers(self):
        self.assertEqual(self.assess_reset(3, 20).score, 45)
        self.assertEqual(self.assess_reset(4, 20).score, 30)
        self.assertEqual(self.assess_reset(7, 20).score, 30)
        self.assertEqual(self.assess_reset(8, 20).score, 18)
        self.assertEqual(self.assess_reset(14, 20).score, 18)
        self.assertEqual(self.assess_reset(15, 20).score, 0)

    def test_usage_thresholds(self):
        self.assertEqual(self.assess_reset(3, 50).score, 0)
        self.assertEqual(self.assess_reset(3, 49).score, 45)
        self.assertEqual(self.assess_reset(10, 30).score, 0)
        self.assertEqual(self.assess_reset(10, 29).score, 18)
        self.assertEqual(self.assess_reset(10, 40).score, 0)

    def test_reason_text(self):
        item = self.assess_reset(3, 30)
        self.assertTrue(any("3 天后重置" in r and "70%" in r
                            for r in item.reasons))

    def test_unknown_usage_hint_no_score(self):
        item = self.assess_reset(5, None)
        self.assertEqual(item.score, 0)
        self.assertTrue(any("未记录用量" in r for r in item.reasons))
        far = self.assess_reset(20, None)
        self.assertFalse(any("未记录用量" in r for r in far.reasons))

    def test_assessment_fields(self):
        item = self.assess_reset(5, 20)
        self.assertEqual(item.next_reset_on, date(2026, 12, 24))
        self.assertEqual(item.reset_days_left, 5)
        plain = assess(Resource(name="P"), self.TODAY)
        self.assertIsNone(plain.next_reset_on)
        self.assertIsNone(plain.reset_days_left)

    def test_waste_stacks_and_caps(self):
        item = self.assess_reset(2, 10, expires_on="2026-12-18")
        self.assertEqual(item.score, 100)
        self.assertEqual(item.raw_score, 145)
        self.assertEqual(item.level, "critical")


if __name__ == "__main__":
    unittest.main()
