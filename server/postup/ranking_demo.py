"""Synthetic acceptance data shared by the local seed script and rating tests."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

from .models import (Achievement, AchievementEvent, AchievementShare, Competition, CompetitionCategory,
                     CompetitionCycle, CompetitionStage, Membership, RankingRule, StudyGroup, TeamParticipation, User)
from .ranking_rules import activate, publish, starter_definition


def seed_ranking(password):
    def account(username, name, role=User.Role.STUDENT, **extra):
        return User.objects.create_user(username, password=password, role=role, full_name=name, **extra)

    teacher = account("demo-teacher", "Ірина Демченко", User.Role.TEACHER)
    other = account("demo-other", "Богдан Озерний", User.Role.TEACHER)
    admin = account("demo-admin", "Оператор демо", is_staff=True, is_superuser=True)
    names = {"daryna": "Дарина Коваль", "marta": "Марта Синиця", "oleh": "Олег Антонюк", "sofia": "Софія Верба",
             "lev": "Лев Калина", "nazar": "Назар Ромашко", "private": "Учень чужої групи"}
    pupils = {key: account("demo-" + key, name) for key, name in names.items()}
    a = StudyGroup.objects.create(owner=teacher, name="А · Дослідники", year=2026)
    b = StudyGroup.objects.create(owner=teacher, name="Б · Олімпіадна підготовка", year=2026)
    past = StudyGroup.objects.create(owner=teacher, name="Підготовка 2024", year=2024)
    foreign = StudyGroup.objects.create(owner=other, name="Чужа група", year=2026)
    archive = StudyGroup.objects.create(owner=teacher, name="Архів 2023", year=2023, archived=True)
    members = {}
    for group, keys in ((a, ["daryna", "marta", "oleh", "sofia", "lev", "nazar"]), (b, ["daryna", "marta"]),
                        (past, ["daryna"]), (foreign, ["daryna", "private"]), (archive, ["nazar"])):
        for key in keys:
            members[group.pk, key] = Membership.objects.create(group=group, student=pupils[key], status="approved")

    informatics = Competition.objects.get(slug="informatics")
    man = Competition.objects.get(slug="man")
    category = CompetitionCategory.objects.create(slug="tournament-demo", name="Учнівські турніри")
    tournament = Competition.objects.create(slug="physics-tournament-demo", category=category,
                                            name="Турнір юних фізиків", team_by_default=True)

    def stages(contest, year, names):
        cycle = CompetitionCycle.objects.create(competition=contest, season=f"{year}/{str(year + 1)[-2:]}")
        return [CompetitionStage.objects.create(cycle=cycle, name=name) for name in names]

    city, region, final, international = stages(informatics, 2026, ("Міський етап", "Обласний етап", "Фінал", "Міжнародний етап"))
    old, = stages(informatics, 2024, ("Всеукраїнський етап",))
    defense, = stages(man, 2026, ("Обласний захист",))
    team_final, = stages(tournament, 2026, ("Всеукраїнський фінал",))
    config = starter_definition()
    config["competitions"] = {
        str(informatics.pk): {"direction": "informatics", "participation": "solo", "sections": {}},
        str(man.pk): {"direction": "research", "participation": "solo",
                      "sections": {"Екологія": "Екологія", "Електроніка": "Електроніка"}},
        str(tournament.pk): {"direction": "physics", "participation": "team", "sections": {}},
    }
    config["stages"] = {str(stage.pk): {"level": level, "year": year} for stage, level, year in (
        (city, "city", 2026), (region, "region", 2026), (final, "national", 2026),
        (international, "international", 2026), (old, "national", 2024), (defense, "region", 2026),
        (team_final, "national", 2026),
    )}
    primary = RankingRule.objects.create(code="r1", title="Кандидат для приймання", definition=config)
    candidate = config | {"levels": config["levels"] | {"national": 90}, "factors": config["factors"] | {"second": 75}}
    comparison = RankingRule.objects.create(code="r2", title="Перевірка чутливості", definition=candidate)
    draft = RankingRule.objects.create(code="draft", title="Чернетка для перевірки", definition=config)
    publish(primary.pk)
    publish(comparison.pk)
    activate(primary.pk)

    records = {}
    timestamp = datetime(2026, 11, 3, 9, tzinfo=timezone.utc)

    def record(key, pupil, stage, sharing, award="", **extra):
        position = len(records) + 1
        day = date(2026, 11, min(position, 28)) if stage != old else date(2025, 3, 3)
        outcome = {"award": award, "result_kind": "award" if award else "participated",
                   "status": "submitted", "academic_year": 2024 if stage == old else 2026}
        item = Achievement.objects.create(
            id=UUID(int=position, version=4), owner=pupils[pupil],
            competition=stage.cycle.competition if stage else None, cycle=stage.cycle if stage else None, stage=stage,
            starts_on=day, version=1,
            submission_count=1, **(outcome | extra),
        )
        now = timestamp + timedelta(seconds=position)
        Achievement.objects.filter(pk=item.pk).update(created_at=now, updated_at=now)
        for group, status in sharing:
            details = {"basis": "known", "comment": "Штучний протокол для локального приймання."}
            if item.participation == "team":
                details["team_member_confirmed"] = True
            decision = (AchievementEvent.objects.create(actor=group.owner, achievement_id=item.pk, version=item.version,
                                                        action=status, group=group, details=details)
                        if status != "submitted" else None)
            AchievementShare.objects.create(achievement=item, membership=members[group.pk, pupil], submitted_at=now,
                                            status=status, decision=decision)
        records[key] = item
        return item

    first, second, third = (f"Диплом {degree} ступеня" for degree in ("I", "II", "III"))
    record("city", "daryna", city, [(a, "verified"), (b, "verified")], first)
    record("region", "daryna", region, [(a, "verified")], first)
    finalist = record("final", "daryna", final, [(a, "verified"), (b, "rejected")], second, score=Decimal("320.5000"))
    record("duplicate", "daryna", final, [(a, "verified"), (b, "submitted")], second, score=Decimal("320.5000"))
    record("research_a", "daryna", defense, [(a, "verified")], first, section="Екологія", topic="Якість води")
    record("research_b", "daryna", defense, [(a, "submitted"), (b, "verified")], third, section="Електроніка", topic="Сенсор вологості")
    team = TeamParticipation.objects.create(name="Спектр", result={"competition": tournament.name, "season": "2026/27",
        "stage": team_final.name, "section": "", "kind": "award", "award": second, "placement": "", "score": None})
    for pupil, status in (("daryna", "verified"), ("marta", "verified"), ("lev", "submitted")):
        record("team_" + pupil, pupil, team_final, [(a, status)], second, participation="team", team=team,
               declared_team="Спектр", declared_members="Приватний перелік учасників")
    record("tie_individual", "oleh", final, [(a, "verified")], second)
    record("fourth", "sofia", city, [(a, "verified")])
    record("prior", "daryna", old, [(past, "verified")])
    record("unknown", "daryna", None, [(a, "verified")], first, competition_proposal="Експериментальний конкурс")
    record("unknown_section", "daryna", defense, [(a, "verified")], first, section="Нова секція")
    record("unknown_award", "daryna", international, [(a, "verified")], "Подяка учасниці")
    record("clarify", "daryna", final, [(a, "clarify")], first)
    record("draft", "daryna", region, [], first, status="draft", description="Приватна чернетка")
    record("no_year", "daryna", region, [(a, "submitted")], first, academic_year=None)
    record("foreign_same_pupil", "daryna", international, [(foreign, "verified")], first)
    record("foreign_pupil", "private", international, [(foreign, "verified")], first)
    record("archived", "nazar", international, [(archive, "verified")], first)
    return {"teacher": teacher, "other": other, "admin": admin, "pupils": pupils,
            "a": a, "b": b, "foreign": foreign, "past": past, "members": members, "records": records,
            "primary": primary, "comparison": comparison, "draft": draft, "finalist": finalist}
