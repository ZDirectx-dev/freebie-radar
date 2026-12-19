import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class ScheduledScanTemplateTests(unittest.TestCase):
    """锁定模板与 CLI 参数的一致性，防止文档与实现漂移。"""

    @classmethod
    def setUpClass(cls):
        cls.template = (ROOT / "examples" / "scheduled-scan.yml").read_text(
            encoding="utf-8"
        )
        cls.readme = (ROOT / "README.md").read_text(encoding="utf-8")

    def test_template_key_content(self):
        for needle in (
            "schedule",
            "workflow_dispatch",
            "contents: read",
            "FREEBIES_JSON",
            "--json",
            "--min-level",
            "upload-artifact",
            "exit $code",
            "code=$?",
            "secrets.FREEBIES_JSON",
            "私有仓库",
        ):
            self.assertIn(needle, self.template)

    def test_readme_documents_template(self):
        self.assertIn("定时扫描与提醒", self.readme)
        self.assertIn("scheduled-scan.yml", self.readme)
        self.assertIn("--min-level", self.readme)


if __name__ == "__main__":
    unittest.main()
