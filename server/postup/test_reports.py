import csv
import io

from django.test import TestCase

from .models import ActiveRankingRule
from .ranking_demo import seed_ranking
from .reports import excel_cell


class AcademicReportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.demo = seed_ranking("Reports-qa-only!")

    def setUp(self):
        self.client.force_login(self.demo["teacher"])

    url = "/api/teacher/reports/"

    def read(self, **filters):
        response = self.client.get(self.url, {"year": 2026, **filters})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        data = response.json()
        return data, {item["key"]: item["count"] for item in data["metrics"]}

    def test_report_and_csv_share_totals_and_sources(self):
        report, metrics = self.read()
        self.assertEqual(metrics, {"students": 6, "records": 15, "shares": 19, "confirmed": 13,
                                  "teams": 1, "team_participations": 2, "unlinked_team": 0, "rating_count": 7})
        self.assertEqual(sum(group["total"] for group in report["groups"]), 19)
        self.assertEqual(sum(group["states"]["current"] for group in report["groups"]), 14)
        self.assertEqual(sum(row["records"] or 0 for row in report["months"]) + report["undated"], 15)
        self.assertEqual(sum(row["confirmed"] for row in report["students"]), 13)
        self.assertEqual(report["version"]["code"], "r1")
        self.assertEqual(next(row["rating"] for row in report["students"] if row["name"] == "Дарина Коваль"), "242.50")
        self.assertTrue(report["csv"].startswith("\ufeff"))
        self.assertIn("\r\n", report["csv"])
        cells = list(csv.reader(io.StringIO(report["csv"].removeprefix("\ufeff"), newline=""), delimiter=";"))
        self.assertTrue(all(len(row) == 10 for row in cells))
        for metric in report["metrics"]:
            self.assertIn([metric["label"], str(metric["count"]), metric["definition"]], [line[:3] for line in cells])
        source_line = next(index for index, line in enumerate(cells) if line[0] == "Джерело")
        self.assertEqual([line[0] for line in cells[source_line + 1:]], [row["id"] for row in report["rows"]])
        self.assertIn("Правила рейтингу", report["csv"])
        self.assertNotIn("Приватний перелік", str(report))
        for key in ("foreign_same_pupil", "foreign_pupil", "archived", "draft", "no_year"):
            self.assertNotIn(str(self.demo["records"][key].pk), str(report))

    def test_filters_empty_and_version_selection(self):
        group_a, group_b = self.demo["a"], self.demo["b"]
        _, a = self.read(group=group_a.pk)
        report_b, b = self.read(group=group_b.pk)
        self.assertEqual((a["shares"], a["confirmed"], b["shares"], b["confirmed"]), (15, 12, 4, 2))
        self.assertEqual(next(row["rating"] for row in report_b["students"] if row["name"] == "Дарина Коваль"), "57.50")
        _, teams = self.read(participation="team")
        self.assertEqual((teams["records"], teams["confirmed"], teams["teams"], teams["team_participations"]), (3, 2, 1, 2))
        report, info = self.read(competition=self.demo["records"]["final"].competition_id, version="r2")
        self.assertEqual((info["records"], info["confirmed"], info["shares"]), (8, 7, 11))
        self.assertEqual(next(row["rating"] for row in report["students"] if row["name"] == "Дарина Коваль"), "67.50")
        empty, metrics = self.read(year=2025)
        self.assertEqual(metrics["records"], 0)
        self.assertEqual(empty["rows"], [])
        self.assertTrue(all(month["records"] is None for month in empty["months"]))
        ActiveRankingRule.objects.all().delete()
        no_rule, counts = self.read()
        self.assertIsNone(counts["rating_count"])
        self.assertIsNone(no_rule["version"])
        self.assertEqual(counts["confirmed"], 13)

    def test_permission_and_changes_invalidate_export_view(self):
        first, _ = self.read()
        self.assertEqual(self.read()[0]["digest"], first["digest"])
        self.assertEqual(self.client.get(self.url, {"group": self.demo["foreign"].pk}).status_code, 404)
        self.assertEqual(self.client.get(self.url, {"version": "draft"}).status_code, 404)
        self.assertEqual(self.client.get(self.url, {"year": "1900"}).status_code, 400)
        daryna = self.demo["members"][self.demo["a"].pk, "daryna"]
        daryna.status = "removed"
        daryna.save(update_fields=["status"])
        changed, _ = self.read()
        self.assertNotEqual(changed["digest"], first["digest"])
        self.assertNotIn(str(self.demo["records"]["team_daryna"].pk), changed["csv"])
        self.client.force_login(self.demo["pupils"]["daryna"])
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 401)

    def test_excel_text_and_quotes(self):
        for text in ("=1+1", " +12", "\ufeff＝1", "\t12", "\n12", "@ім’я", "  -опис"):
            self.assertEqual(excel_cell(text), "'" + text)
        name = 'Лапки "і" крапка; кома\nу двох рядках'
        record = self.demo["records"]["unknown"]
        record.competition_proposal = name
        record.award = "=1+1"
        record.save(update_fields=["competition_proposal", "award"])
        report, _ = self.read()
        cells = list(csv.reader(io.StringIO(report["csv"], newline=""), delimiter=";"))
        source = next(line for line in cells if line[0] == str(record.pk))
        self.assertEqual(source[2], name)
        self.assertEqual(source[5], "'=1+1")
