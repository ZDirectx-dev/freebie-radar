import unittest
from datetime import date

from freebie_radar.core import Resource, assess, assess_all
from freebie_radar.report import html_report, markdown_report


class AssessTests(unittest.TestCase):
    def test_expiring_and_almost_full_is_critical(self):
        item = Resource.from_dict(
            {
                "name": "Cloud",
                "category": "cloud",
                "quota": "4 vCPU",
                "used_percent": 96,
                "expires_on": "2026-12-18",
            }
        )
        result = assess(item, date(2026, 12, 16))
        self.assertEqual(result.level, "critical")
        self.assertEqual(result.days_left, 2)
        self.assertGreaterEqual(result.score, 75)

    def test_healthy_resource_is_ok(self):
        item = Resource.from_dict({"name": "Storage", "used_percent": 10})
        result = assess(item, date(2026, 12, 16))
        self.assertEqual(result.level, "ok")
        self.assertEqual(result.score, 0)

    def test_sort_and_reports(self):
        items = [
            Resource.from_dict({"name": "Safe"}),
            Resource.from_dict({"name": "Risky", "idle_deadline": "2026-12-20"}),
        ]
        assessed = assess_all(items, date(2026, 12, 16))
        self.assertEqual(assessed[0].resource.name, "Risky")
        self.assertIn("Risky", markdown_report(assessed, date(2026, 12, 16)))
        self.assertIn("Freebie Radar", html_report(assessed, date(2026, 12, 16)))


if __name__ == "__main__":
    unittest.main()
