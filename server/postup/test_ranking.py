from decimal import Decimal
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from .models import ActiveRankingRule, RankingRule
from .portfolio import result_values
from .ranking_demo import seed_ranking
from .ranking_rules import compile_definition


class RankingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.demo = seed_ranking("Postup-test-ranking!")

    def setUp(self):
        self.teacher = self.demo["teacher"]
        self.pupil = self.demo["pupils"]["daryna"]
        self.records = self.demo["records"]
        self.a, self.b = self.demo["a"], self.demo["b"]
        self.client.force_login(self.teacher)

    def get_ranking(self, student=None, **query):
        path = "/api/teacher/ranking/" + (f"{student.pk}/" if student else "")
        response = self.client.get(path, query)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        return response.json()

    def assert_reason(self, result, key, reason):
        row = next(item for item in result["entries"] if item["id"] == str(self.records[key].pk))
        self.assertEqual(row["reason"], reason)
        return row

    def decide(self, record, group, action, **extras):
        record.refresh_from_db()
        share = record.shares.get(membership__group=group)
        response = self.client.post(f"/api/achievements/{record.pk}/review/{group.pk}/", {
            "request_id": str(uuid4()), "action": action, "version": record.version, "share_revision": share.revision,
            "materials_revision": record.materials_revision, "comment": "Штучне рішення", **extras,
        }, content_type="application/json")
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def test_leaderboard_ties_team_and_comparison(self):
        data = self.get_ranking(year=2026, compare="r2")
        self.assertEqual([(row["rank"], row["total"]) for row in data["rows"]], [
            (1, "242.50"), (2, "80.00"), (2, "80.00"), (4, "3.75"), (None, None), (None, None),
        ])
        self.assertEqual(data["teams"], 1)
        self.assertEqual(data["rows"][0]["compare"], {"rank": 1, "total": "217.50", "change": "-25.00"})
        self.assertEqual(self.get_ranking(year=2026, group=self.a.pk)["rows"][0]["total"], "210.00")
        self.assertEqual(self.get_ranking(year=2026, group=self.b.pk)["rows"][0]["total"], "57.50")
        self.assertEqual(self.get_ranking(year=2026, competition=self.records["final"].competition_id)["rows"][0]["total"], "80.00")
        self.assertEqual(self.get_ranking(year=2026, direction="research")["rows"][0]["total"], "82.50")
        self.assertEqual(self.get_ranking(year=2025)["rows"], [])
        self.assertEqual(self.get_ranking(year=2024)["rows"][0]["total"], "15.00")

    def test_detail_provenance_missing_and_timeline(self):
        data = self.get_ranking(self.pupil, year=2026)
        self.assertEqual(sum(Decimal(item["amount"]) for item in data["entries"] if item["amount"]), Decimal(data["total"]))
        self.assertEqual(data["timeline_kind"], "reconstructed")
        self.assertEqual([(row["year"], row["total"]) for row in data["timeline"]], [(2024, "15.00"), (2025, None), (2026, "242.50")])
        self.assertEqual(self.assert_reason(data, "final", "counted")["original"]["score"], "320.5000")
        self.assertEqual(self.assert_reason(data, "duplicate", "duplicate")["replaces"], str(self.records["final"].pk))
        for key, reason in {"city": "cycle_max", "region": "cycle_max", "unknown": "unmapped_event", "no_year": "year_missing",
                            "unknown_section": "unmapped_section", "unknown_award": "unmapped_result", "clarify": "unconfirmed"}.items():
            self.assert_reason(data, key, reason)
        for key in ("draft", "foreign_same_pupil", "foreign_pupil", "team_marta", "archived"):
            self.assertNotIn(str(self.records[key].pk), str(data))
        self.assertNotIn("Приватний перелік", str(data))
        self.assert_reason(self.get_ranking(self.pupil, year=2026, group=self.b.pk), "final", "unconfirmed")

    def test_access_matrix(self):
        path = f"/api/teacher/ranking/{self.pupil.pk}/"
        self.assertEqual(self.client.get(path, {"group": self.demo["foreign"].pk}).status_code, 404)
        self.assertEqual(self.client.get(f"/api/teacher/ranking/{self.demo['pupils']['private'].pk}/").status_code, 404)
        self.assertEqual(self.client.get(path, {"version": "draft"}).status_code, 404)
        self.assertEqual(self.client.get("/api/portfolio/ranking/").status_code, 403)
        self.client.force_login(self.demo["other"])
        foreign = self.get_ranking(self.pupil)
        self.assertEqual(foreign["total"], "180.00")
        self.assertNotIn(str(self.records["final"].pk), str(foreign))
        self.client.force_login(self.pupil)
        self.assertEqual(self.client.get(path).status_code, 403)
        personal = self.client.get("/api/portfolio/ranking/", {"student": self.demo['pupils']['nazar'].pk,
                                                               "compare": "r2", "version": "draft"}).json()
        self.assertEqual(personal["version"]["code"], "r1")
        self.assertEqual(personal["total"], "342.50")
        self.assert_reason(personal, "draft", "draft")
        self.assertNotIn("Марта Синиця", str(personal))
        self.assertNotIn("rows", personal)
        self.client.logout()
        self.assertEqual(self.client.get(path).status_code, 401)
        self.assertEqual(self.client.get("/api/portfolio/ranking/").status_code, 401)

    def test_revocation_new_evidence_and_basis_removal(self):
        self.decide(self.records["final"], self.a, "confirmation_revoked")
        data = self.get_ranking(self.pupil, group=self.a.pk)
        self.assert_reason(data, "final", "unconfirmed")
        self.assert_reason(data, "duplicate", "counted")
        self.decide(self.records["duplicate"], self.a, "confirmation_revoked")
        self.assertEqual(self.get_ranking(self.pupil, group=self.a.pk)["total"], "180.00")
        evidence = self.records["research_b"]
        self.client.force_login(self.pupil)
        path = f"/api/achievements/{evidence.pk}/evidence/"
        response = self.client.patch(path, {"revision": evidence.revision, "evidence": "link",
            "results_url": "https://results.example.invalid/protocol"}, content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.client.force_login(self.teacher)
        data = self.get_ranking(self.pupil, group=self.b.pk)
        self.assert_reason(data, "research_b", "materials")
        self.assertEqual(data["total"], "25.00")
        self.decide(evidence, self.b, "materials_seen")
        self.assertEqual(self.get_ranking(self.pupil, group=self.b.pk)["total"], "57.50")
        self.decide(evidence, self.b, "confirmation_revoked")
        self.decide(evidence, self.b, "verified", basis="protocol", use_link=True)
        self.client.force_login(self.pupil)
        response = self.client.patch(path, {"revision": evidence.revision, "evidence": "not_issued", "results_url": ""},
                                     content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.client.force_login(self.teacher)
        self.assert_reason(self.get_ranking(self.pupil, group=self.b.pk), "research_b", "unconfirmed")

    def test_resubmission_and_membership_change(self):
        record = self.records["research_b"]
        path = f"/api/achievements/{record.pk}/"
        self.client.force_login(self.pupil)
        response = self.client.patch(path, result_values(record) | {"revision": record.revision, "award": "Диплом I ступеня"},
                                     content_type="application/json")
        self.assertEqual(response.status_code, 200, response.content)
        response = self.client.post(path + "submit/", {"revision": response.json()["revision"], "group_ids": [self.b.pk]},
                                    content_type="application/json")
        self.assertEqual(response.status_code, 200, response.content)
        self.client.force_login(self.teacher)
        self.assert_reason(self.get_ranking(self.pupil, group=self.b.pk), "research_b", "unconfirmed")
        self.decide(record, self.b, "verified", basis="known")
        self.assertEqual(self.get_ranking(self.pupil, group=self.b.pk)["total"], "75.00")
        member = self.demo["members"][self.b.pk, "daryna"]
        member.status = "removed"
        member.save(update_fields=["status"])
        self.assertEqual(self.client.get(f"/api/teacher/ranking/{self.pupil.pk}/", {"group": self.b.pk}).status_code, 404)
        self.assertEqual(self.get_ranking(self.pupil)["total"], "210.00")

    def test_conflicting_canonical_results_are_excluded(self):
        duplicate = self.records["duplicate"]
        duplicate.score = Decimal("321.0000")
        duplicate.save(update_fields=["score"])
        data = self.get_ranking(self.pupil)
        self.assert_reason(data, "final", "conflicting")
        self.assert_reason(data, "duplicate", "conflicting")
        self.assertEqual(data["total"], "212.50")

    def test_admin_preview_publication_activation_and_immutability(self):
        self.client.force_login(self.demo["admin"])
        url = reverse("admin:postup_rankingrule_changelist")
        draft = self.demo["draft"]

        def action(name):
            return self.client.post(url, {"action": name, "_selected_action": [draft.pk]}, follow=True)

        self.assertContains(action("preview_ranking"), "Чернетка пройшла валідацію")
        self.assertContains(action("activate_ranking"), "Спершу опублікуйте правила.")
        self.assertEqual(ActiveRankingRule.objects.get().rule.code, "r1")
        self.assertContains(action("publish_ranking"), "Правила опубліковано.")
        self.assertEqual(ActiveRankingRule.objects.get().rule.code, "r1")
        draft.refresh_from_db()
        original = draft.snapshot
        edit = reverse("admin:postup_rankingrule_change", args=[draft.pk])
        self.assertEqual(self.client.post(edit, {"title": "Змінено", "code": "rewrite", "definition": "{}"}).status_code, 403)
        self.assertContains(action("activate_ranking"), "Змінено активну версію рейтингу.")
        self.assertEqual(ActiveRankingRule.objects.get().rule.code, "draft")
        self.assertEqual(RankingRule.objects.get(pk=draft.pk).snapshot, original)
        draft.title = "Змінено"
        with self.assertRaises(ValidationError):
            draft.save()
        with self.assertRaises(ValidationError):
            draft.delete()
        self.client.force_login(self.teacher)
        self.assertEqual(self.get_ranking()["version"]["code"], "draft")
        self.assertEqual(self.get_ranking(version="r1")["version"]["code"], "r1")

    def test_rule_validation_and_frozen_classification(self):
        draft = self.demo["draft"]
        with self.assertRaises(ValidationError):
            compile_definition(draft.definition | {"factors": draft.definition["factors"] | {"first": 1.5}})
        with self.assertRaises(ValidationError):
            compile_definition(draft.definition | {"awards": {" Diploma ": "first", "diploma": "second"}})
        record = self.records["final"]
        record.stage.name = "Змінена назва каталогу"
        record.stage.save(update_fields=["name"])
        data = self.get_ranking(self.pupil)
        item = self.assert_reason(data, "final", "counted")
        self.assertEqual(item["stage"], "Фінал")
        self.assertEqual(item["original"]["stage"], "Змінена назва каталогу")
