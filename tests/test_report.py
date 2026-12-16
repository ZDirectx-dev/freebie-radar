import unittest
from datetime import date

from freebie_radar.core import Resource, assess, assess_all
from freebie_radar.report import (
    deadline_text,
    html_report,
    markdown_report,
    terminal_report,
)

TODAY = date(2026, 12, 16)


def assessed_one(**kwargs):
    kwargs.setdefault("name", "R")
    return assess(Resource.from_dict(kwargs), TODAY)


class TerminalReportTests(unittest.TestCase):
    def test_empty(self):
        self.assertIn("还没有资源", terminal_report([]))

    def test_shows_deadline_date_and_kind(self):
        out = terminal_report([assessed_one(idle_deadline="2027-01-10")])
        self.assertIn("最近期限：2027-01-10 闲置删除（25 天后）", out)

    def test_raw_score_shown_when_capped(self):
        item = assessed_one(
            expires_on="2026-12-01", used_percent=99, last_used_on="2026-01-01"
        )
        self.assertIn("原始分", terminal_report([item]))

    def test_deadline_without_days_left_and_safe_url_shown(self):
        from freebie_radar.core import Assessment

        item = Assessment(
            resource=Resource(name="R", url="https://example.com/x"),
            score=10,
            level="ok",
            reasons=("x",),
            next_deadline=date(2027, 1, 10),
            days_left=None,
            next_deadline_kind="expires",
        )
        self.assertEqual(deadline_text(item), "2027-01-10 到期")
        self.assertIn("https://example.com/x", terminal_report([item]))

    def test_unsafe_url_hidden_even_if_constructed_directly(self):
        item = assess(Resource(name="X", url="javascript:alert(1)"), TODAY)
        out = terminal_report([item])
        self.assertNotIn("javascript:", out)
        self.assertIn("已隐藏", out)


class MarkdownReportTests(unittest.TestCase):
    def test_empty(self):
        self.assertIn("暂无资源", markdown_report([], TODAY))

    def test_injection_escaped(self):
        item = assessed_one(
            name="A|B](http://evil)",
            category="x|y",
            quota="1|2",
            url="https://example.com/a_(b)",
        )
        out = markdown_report([item], TODAY)
        self.assertIn(r"A\|B\](http://evil)", out)
        self.assertNotIn("[A|B](http://evil)]", out)
        self.assertIn("x\\|y", out)
        # 合法链接保留，括号已编码
        self.assertIn("(<https://example.com/a_%28b%29>)", out)
        # 表格行仍只有 9 个未转义竖线（8 列，含备注列）
        row = [ln for ln in out.splitlines() if "evil" in ln][0]
        self.assertEqual(row.replace("\\|", "").count("|"), 9)

    def test_newline_and_html_in_name_neutralized(self):
        item = assess(Resource(name="a\nb<script>alert(1)</script>"), TODAY)
        out = markdown_report([item], TODAY)
        self.assertNotIn("<script>", out)
        self.assertIn("&lt;script&gt;", out)
        rows = [ln for ln in out.splitlines() if ln.startswith("|")]
        self.assertEqual(len(rows), 3)  # header + separator + 1 row

    def test_javascript_url_not_linked(self):
        item = assess(Resource(name="X", url="javascript:alert(1)"), TODAY)
        out = markdown_report([item], TODAY)
        self.assertNotIn("javascript:", out)

    def test_deadline_column(self):
        out = markdown_report([assessed_one(expires_on="2027-01-31")], TODAY)
        self.assertIn("最近期限", out)
        self.assertIn("2027-01-31 到期（46 天后）", out)


class HtmlReportTests(unittest.TestCase):
    def test_empty(self):
        self.assertIn("暂无资源", html_report([], TODAY))

    def test_javascript_href_blocked_even_if_constructed_directly(self):
        item = assess(Resource(name="X", url="javascript:alert(1)"), TODAY)
        out = html_report([item], TODAY)
        self.assertNotIn("javascript:", out)
        self.assertNotIn("<a href", out)

    def test_name_escaped_and_safe_link_kept(self):
        item = assessed_one(name="<b>X</b>", url="https://example.com/?a=1&b=2")
        out = html_report([item], TODAY)
        self.assertIn("&lt;b&gt;X&lt;/b&gt;", out)
        self.assertIn('href="https://example.com/?a=1&amp;b=2"', out)

    def test_deadline_and_raw_score_shown(self):
        item = assessed_one(
            expires_on="2026-12-01", used_percent=99, last_used_on="2026-01-01"
        )
        out = html_report([item], TODAY)
        self.assertIn("最近期限：2026-12-01 到期（已过 15 天）", out)
        self.assertIn("原始分", out)


class DeadlineTextTests(unittest.TestCase):
    def test_variants(self):
        self.assertEqual(deadline_text(assessed_one()), "")
        self.assertIn("就是今天", deadline_text(assessed_one(expires_on="2026-12-16")))
        self.assertIn("已过 1 天", deadline_text(assessed_one(expires_on="2026-12-15")))

    def test_sort_and_reports_smoke(self):
        items = [
            Resource.from_dict({"name": "Safe"}),
            Resource.from_dict({"name": "Risky", "idle_deadline": "2026-12-20"}),
        ]
        assessed = assess_all(items, TODAY)
        self.assertEqual(assessed[0].resource.name, "Risky")
        self.assertIn("Risky", markdown_report(assessed, TODAY))
        self.assertIn("Freebie Radar", html_report(assessed, TODAY))



class NotesAndUrlHardeningReportTests(unittest.TestCase):
    def test_notes_shown_in_all_reports_escaped(self):
        item = assessed_one(notes="小心|注入<script>alert(1)</script>")
        terminal = terminal_report([item])
        self.assertIn("备注：小心|注入<script>alert(1)</script>", terminal)
        markdown = markdown_report([item], TODAY)
        self.assertIn("备注", markdown)
        self.assertIn(r"小心\|注入&lt;script&gt;", markdown)
        self.assertNotIn("<script>", markdown)
        html_out = html_report([item], TODAY)
        self.assertIn("备注：小心|注入&lt;script&gt;", html_out)
        self.assertNotIn("<script>", html_out)

    def test_credential_and_bad_port_urls_blocked_in_reports(self):
        for url in (
            "https://user:pass@example.com/",
            "http://[::1]:abc/x",
            "https://exa\u202emple.com",
        ):
            with self.subTest(url=url):
                item = assess(Resource(name="X", url=url), TODAY)
                self.assertNotIn(url, terminal_report([item]))
                self.assertNotIn(url, markdown_report([item], TODAY))
                self.assertNotIn("<a href", html_report([item], TODAY))

class ControlCharacterHardeningTests(unittest.TestCase):
    """成功展示路径同样不允许控制符注入伪造行/终端序列。"""

    CTRL_NAME = "A\x1b[31mR\nED\u202e"

    def _item(self):
        return assess(
            Resource(
                name=self.CTRL_NAME,
                category="c\x1b[32m",
                quota="1\rTB",
                notes="n\n|ote",
                url="https://example.com/x",
            ),
            TODAY,
        )

    def test_all_reports_have_no_raw_control_chars(self):
        item = self._item()
        outputs = (
            terminal_report([item]),
            markdown_report([item], TODAY),
            html_report([item], TODAY),
        )
        for out in outputs:
            with self.subTest(out=out[:40]):
                self.assertNotIn("\x1b", out)
                self.assertNotIn("\r", out)
                self.assertNotIn("\u202e", out)
                self.assertIn("x1b", out)  # 控制符转为可见转义
        # Markdown 还要再转义反斜杠与方括号，故是 A\\x1b\[31mR
        self.assertIn("A\\\\x1b\\[31mR", outputs[1])
        # 字段里的换行不得伪造出表格行或 <article> 之外的结构
        md = outputs[1]
        self.assertEqual(len([line for line in md.splitlines() if line.startswith("|")]), 3)
        self.assertIn("<a href=", outputs[2])

    def test_newline_in_reasons_and_notes_neutralized(self):
        from freebie_radar.core import Assessment

        item = Assessment(
            resource=Resource(name="R", notes="n\n伪造行"),
            score=10,
            level="ok",
            reasons=("已到期 1 天\n伪造行",),
            next_deadline=None,
            days_left=None,
        )
        terminal = terminal_report([item])
        # reasons 与 notes 各占一行：字段里的换行没有伪造出额外行
        self.assertEqual(len(terminal.splitlines()), 5)
        for out in (
            terminal,
            markdown_report([item], TODAY),
            html_report([item], TODAY),
        ):
            self.assertIn("\\n伪造行", out)
            self.assertNotIn("\u202e", out)


if __name__ == "__main__":
    unittest.main()
