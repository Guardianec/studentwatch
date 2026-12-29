import csv
import hashlib
import io
import json
import unicodedata
from collections import Counter, defaultdict
from datetime import date

from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET

from .api import analysis_available, endpoint, invalid
from .models import Achievement, ActiveRankingRule, Competition, RankingRule, StudyGroup, User
from .portfolio import Status, missing
from .ranking import confirmation, evaluate, rule_data, shares_with_basis, totals
from .ranking_rules import normalized, points
from .review import positive
from .workspace import scope

METRICS = {
    "students": ("Учні в обсязі", "Унікальні учні з чинним членством у групах року або видимими поданнями за рік."),
    "records": ("Досягнення", "Один запис за ідентифікатором, навіть коли його подали в кілька груп."),
    "shares": ("Групові подання", "Одна пара запис–група з чинним доступом."),
    "confirmed": ("Підтверджені записи", "Записи з хоча б одним чинним підтвердженням за актуальними матеріалами в обраних групах."),
    "teams": ("Командні результати", "Унікальні пов’язані командні результати з підтвердженою участю хоча б одного учня."),
    "team_participations": ("Підтверджені командні участі", "Унікальні пари учень–спільний командний результат."),
    "unlinked_team": ("Командні записи без зв’язку", "Підтверджені командні записи, яким ще не призначено спільний результат."),
    "rating_count": ("Рейтингові внески", "Внески, зараховані чинним розрахунком за обраною версією правил."),
}
STATES = {"current": "Підтверджено", "submitted": "На перевірці", "clarify": "Уточнення",
          "rejected": "Відхилено", "materials": "Нові матеріали", "stale": "Повторна перевірка"}


def excel_cell(value):
    if not isinstance(value, str):
        return value
    for char in unicodedata.normalize("NFKC", value):
        if char in "\t\r\n=+-@":
            return "'" + value
        if not (char.isspace() or unicodedata.category(char) in {"Cc", "Cf"}):
            break
    return value


def as_csv(report):
    output = io.StringIO(newline="")
    writer = csv.writer(output, delimiter=";", quoting=csv.QUOTE_ALL)
    output.write("\ufeff")

    def row(*cells):
        writer.writerow([*(excel_cell(cell) for cell in cells), *([""] * (10 - len(cells)))])

    row("Академічний звіт Поступу", report["period"], report["generated"])
    for label, value in report["filters"].items():
        row(label, value)
    row()
    row("Показник", "Кількість", "Визначення")
    for item in report["metrics"]:
        row(item["label"], item["count"], item["definition"])
    row()
    row("Група", *STATES.values(), "Усі подання")
    for group in report["groups"]:
        row(group["name"], *(group["states"][key] for key in STATES), group["total"])
    row()
    row("Дата події", "Досягнень", "Підтверджених")
    for month in report["months"]:
        row(month["month"], month["records"], month["confirmed"])
    row("Поза календарем або без дати", report["undated"])
    row()
    row("Напрям довідника", "Досягнень", "Підтверджених")
    for category in report["categories"]:
        row(category["name"], category["records"], category["confirmed"])
    row()
    row("Учень", "Досягнень", "Групових подань", "Підтверджених", "Рейтинговий бал")
    for student in report["students"]:
        row(student["name"], student["records"], student["shares"], student["confirmed"],
            student["rating"].replace(".", ",") if student["rating"] is not None else "")
    row()
    row("Джерело", "Учень", "Конкурс", "Етап і секція", "Дата події", "Оригінальний результат", "Участь",
        "Групових подань", "Підтверджено", "Рейтинговий внесок")
    for item in report["rows"]:
        row(str(item["id"]), item["student"], item["contest"], item["track"], item["date"], item["result"],
            item["participation"], item["shares"], "Так" if item["confirmed"] else "Ні",
            item["rating"].replace(".", ",") if item["rating"] is not None else "")
    return output.getvalue()


def fingerprint(data):
    return hashlib.sha256(json.dumps(data, cls=DjangoJSONEncoder, sort_keys=True).encode()).hexdigest()


def read_report(request):
    today = timezone.localdate()
    year = positive(request.GET.get("year"), maximum=2099) or today.year - (today.month < 9)
    if year < 2000:
        invalid({"year": "Оберіть навчальний рік від 2000 до 2099."})
    start, end = date(year, 9, 1), date(year + 1, 8, 31)
    group_id = positive(request.GET.get("group"))
    group_qs = StudyGroup.objects.filter(owner=request.user, archived=False)
    if group_id:
        group_qs = group_qs.filter(pk=group_id)
    groups = {group.pk: {"name": group.name, "year": group.year, "states": dict.fromkeys(STATES, 0), "total": 0}
              for group in group_qs.order_by("name", "pk")}
    if group_id and not groups:
        missing()
    contest_id = positive(request.GET.get("competition"))
    contest = Competition.objects.filter(pk=contest_id).first() if contest_id else None
    if contest_id and not contest:
        missing()
    participation = request.GET.get("participation", "")
    if participation and participation not in Achievement.Participation.values:
        invalid({"participation": "Оберіть вид участі."})
    versions = list(RankingRule.objects.filter(published_at__isnull=False))
    active_id = ActiveRankingRule.objects.filter(pk=1).values_list("rule_id", flat=True).first()
    selected = request.GET.get("version", "")
    rule = next((item for item in versions if (item.code == selected if selected else item.pk == active_id)), None)
    if selected and rule is None:
        missing()

    members, shares, _ = scope(request, year=year)
    shares = shares.filter(achievement__academic_year=year, achievement__status=Status.SUBMITTED,
                           achievement__owner__role=User.Role.STUDENT)
    if contest_id:
        shares = shares.filter(achievement__competition_id=contest_id)
    if participation:
        shares = shares.filter(achievement__participation=participation)
    roster = dict(members.filter(student__role=User.Role.STUDENT).values_list("student_id", "student__full_name"))
    records, reviews = {}, defaultdict(list)
    open_shares = Counter()
    valid, counts, teams, participants = set(), Counter(), set(), set()
    for share in shares_with_basis(shares).select_related("achievement__competition__category"):
        record, gid = share.achievement, share.membership.group_id
        if gid not in groups:
            continue
        record.latest_attachment = share.latest
        records[record.pk] = record
        reviews[record.pk].append(share)
        roster[record.owner_id] = record.owner.full_name
        eligible, reason = confirmation(record, [share], share.latest)
        state = "current" if eligible else reason if share.status == Status.VERIFIED else share.status
        if state not in STATES:
            state = "submitted"
        if state not in ("current", "rejected"):
            open_shares[record.pk] += 1
        groups[gid]["states"][state] += 1
        groups[gid]["total"] += 1
        if eligible:
            valid.add(record.pk)
            if record.team_id and record.participation == Achievement.Participation.TEAM:
                teams.add(record.team_id)
                participants.add((record.team_id, record.owner_id))

    by_student = defaultdict(list)
    rows, student_rows, categories = [], [], defaultdict(Counter)
    months = {f"{year + (month < 9)}-{month:02d}": Counter() for month in (*range(9, 13), *range(1, 9))}
    for record in records.values():
        by_student[record.owner_id].append(record)
        category = record.competition.category.name if record.competition_id else "Поза довідником"
        confirmed = record.pk in valid
        categories[category].update({"records": 1, "confirmed": int(confirmed)})
        if record.starts_on and start <= record.starts_on <= end:
            months[record.starts_on.strftime("%Y-%m")].update({"records": 1, "confirmed": int(confirmed)})
        else:
            counts["undated"] += 1
        if confirmed and record.participation == Achievement.Participation.TEAM and not record.team_id:
            counts["unlinked_team"] += 1

    for uid, name in sorted(roster.items(), key=lambda item: (normalized(item[1]), item[0])):
        items = by_student[uid]
        rated = evaluate(items, reviews, rule.snapshot) if rule else []
        student_total, contributions = totals(rated)
        amounts = {item["id"]: points(item["amount"]) for item in rated}
        counts["rating_count"] += contributions
        student_rows.append({"name": name, "records": len(items), "shares": sum(len(reviews[item.pk]) for item in items),
                             "confirmed": sum(item.pk in valid for item in items), "rating": points(student_total)})
        for item in items:
            outcome = item.shared_result()
            result = " · ".join(filter(None, (outcome["award"], outcome["placement"], outcome["score"])))
            rows.append({"id": item.pk, "student": name, "contest": outcome["competition"] or "Конкурс не вказано",
                         "track": " · ".join(filter(None, (outcome["season"], outcome["stage"], outcome["section"]))),
                         "date": item.starts_on, "result": result or item.get_result_kind_display(),
                         "participation": item.get_participation_display(), "shares": len(reviews[item.pk]),
                         "confirmed": item.pk in valid, "rating": amounts.get(item.pk)})

    counts.update({"students": len(roster), "records": len(records), "shares": sum(len(items) for items in reviews.values()),
                   "confirmed": len(valid), "teams": len(teams), "team_participations": len(participants)})
    result = {
        "period": f"{year}/{str(year + 1)[-2:]} · {start:%d.%m.%Y} – {end:%d.%m.%Y}", "year": year,
        "filters": {"Група": groups[group_id]["name"] if group_id else "Усі доступні групи",
                    "Конкурс": contest.name if contest else "Усі конкурси",
                    "Участь": Achievement.Participation(participation).label if participation else "Усі види",
                    "Правила рейтингу": f"{rule.code} · {rule.title}" if rule else "Правила ще не активовано"},
        "version": rule_data(rule) if rule else None, "versions": [rule_data(item) for item in versions],
        "metrics": [{"key": key, "label": label, "definition": definition,
                     "count": None if key == "rating_count" and not rule else counts[key]}
                    for key, (label, definition) in METRICS.items()],
        "states": [{"key": key, "label": label} for key, label in STATES.items()],
        "groups": [group for group in groups.values() if group_id or group["year"] == year or group["total"]],
        "undated": counts["undated"],
        "months": [{"month": month, "records": total["records"] or None,
                    "confirmed": total["confirmed"] if total else None} for month, total in months.items()],
        "categories": [{"name": key, **value} for key, value in sorted(categories.items(), key=lambda item: normalized(item[0]))],
        "students": student_rows, "rows": rows,
    }
    if analysis_available(request) and settings.LOCAL_ANALYSIS_RELEASE in ("0.8.1", "0.9.0", "0.9.1", "1.0.0", "1.0.1"):
        states = Counter()
        for group in result["groups"]:
            states.update(group["states"])
        for row in rows:
            row["open_shares"] = open_shares[row["id"]]
        result["facts"] = {
            "already_confirmed_open": [sum(open_shares[pk] for pk in valid)],
            "first_confirmation_candidates": [len(open_shares.keys() - valid)],
            "records": [len(records)], "confirmed": [len(valid)], "without_confirmation": [len(records) - len(valid)],
            "shares": [counts["shares"]], "extra_shares": [counts["shares"] - len(records)],
            "multi_group_records": [sum(len(items) > 1 for items in reviews.values())],
            "teams": [len(teams)], "team_participations": [len(participants)], "unlinked_team": [counts["unlinked_team"]],
            "undated": [counts["undated"]],
            "review_queue": [states["submitted"], states["clarify"], states["materials"], states["stale"]],
            "closed_shares": [states["current"], states["rejected"]],
        }
    scope_revision = [year, group_id, contest_id, participation, selected, sorted(groups),
                      rule.snapshot if rule else None]
    digest = fingerprint(result)
    return result, digest, scope_revision


def report_analysis_available(request):
    return analysis_available(request) and settings.LOCAL_ANALYSIS_RELEASE in ("0.8.0", "0.8-rc2", "0.8-rc3", "0.8.1", "0.9.0", "0.9.1", "1.0.0", "1.0.1")


@require_GET
@endpoint(User.Role.TEACHER)
def academic_report(request):
    result, digest, _ = read_report(request)
    result["generated"] = timezone.localtime().strftime("%d.%m.%Y %H:%M:%S · Europe/Kyiv")
    if report_analysis_available(request):
        result["report_analysis"] = True
    return JsonResponse({**result, "digest": digest, "csv": as_csv(result)})


@require_GET
@endpoint(User.Role.TEACHER)
@transaction.atomic
def report_evidence(request):
    if not report_analysis_available(request):
        missing()
    result, digest, scope_revision = read_report(request)
    namespace = fingerprint([settings.DATABASES["default"]["NAME"], request.user.pk, scope_revision])
    allowed = {"records", "confirmed", "shares", "teams", "team_participations"}
    return JsonResponse({
        "digest": digest,
        "scope": namespace,
        **({"facts": result["facts"]} if "facts" in result else {}),
        "metrics": {item["key"]: item["count"] for item in result["metrics"] if item["key"] in allowed},
    })
