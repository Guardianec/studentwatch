from collections import defaultdict

from django.db.models import Exists, OuterRef, Q, Subquery
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET

from .api import endpoint, invalid
from .models import Achievement, ActiveRankingRule, Attachment, RankingRule, StudyGroup, User
from .portfolio import Status, missing, teacher_memberships
from .ranking_rules import LEVELS, OUTCOMES, normalized, points
from .review import matching_shares, pagination, positive, with_materials


def confirmation(record, shares, latest):
    eligible = []
    reason = "unconfirmed"
    for share in shares:
        if share.status != Status.VERIFIED:
            continue
        decision = share.decision
        if (not decision or decision.action != Status.VERIFIED or decision.achievement_id != record.pk
                or decision.group_id != share.membership.group_id or decision.version != record.version):
            reason = "stale"
            continue
        if max(latest or 0, record.link_revision) > share.seen_materials:
            reason = "materials"
            continue
        if record.participation == Achievement.Participation.TEAM and decision.details.get("team_member_confirmed") is not True:
            reason = "stale"
            continue
        eligible.append(share)
    return eligible, reason


def score_record(record, reviews, snapshot):
    original = record.shared_result()
    eligible, reason = confirmation(record, reviews, record.latest_attachment)
    contest = snapshot["competitions"].get(str(record.competition_id))
    stage = snapshot["stages"].get(str(record.stage_id))
    value = {"id": record.pk, "original": original, "date": record.starts_on, "year": record.academic_year,
             "participation": record.participation, "stage": stage and stage["name"], "contest": contest and contest["name"],
             "groups": [{"id": share.membership.group_id, "name": share.membership.group.name,
                         "status": share.status, "eligible": share in eligible} for share in reviews],
             "reason": reason, "amount": None, "raw": None}
    if record.status == Status.DRAFT:
        return value | {"reason": "draft"}
    if not record.academic_year:
        return value | {"reason": "year_missing"}
    if not eligible or record.status != Status.SUBMITTED:
        return value
    if not (contest and stage and stage["competition"] == record.competition_id
            and stage["cycle"] == record.cycle_id and contest["participation"] == record.participation):
        return value | {"reason": "unmapped_event"}
    if stage["year"] != record.academic_year:
        return value | {"reason": "year_mismatch"}
    section = normalized(record.section)
    sections = contest["sections"]
    if (sections and section not in sections) or (not sections and section):
        return value | {"reason": "unmapped_section"}
    if record.participation == Achievement.Participation.TEAM:
        if not record.team_id:
            return value | {"reason": "unlinked_team"}
        if any(record.team.result.get(key) != original[key] for key in ("kind", "award", "placement", "score")):
            return value | {"reason": "team_mismatch"}
    award = normalized(record.award)
    placement = normalized(record.placement)
    award_tier = snapshot["awards"].get(award)
    placement_tier = snapshot["placements"].get(placement)
    if record.result_kind == Achievement.Result.PARTICIPATED:
        tier = "participated" if not (award or placement) else None
    else:
        tier = award_tier or placement_tier
        if (record.result_kind == Achievement.Result.AWARD and not award_tier
                or record.result_kind == Achievement.Result.PLACEMENT and not placement_tier
                or award and not award_tier or placement and not placement_tier
                or award_tier and placement_tier and award_tier != placement_tier):
            tier = None
    if tier is None:
        return value | {"reason": "unmapped_result"}
    base, factor = snapshot["levels"][stage["level"]], snapshot["factors"][tier]
    return value | {"reason": "counted", "raw": base * factor, "base": base, "factor": factor,
                    "level": LEVELS[stage["level"]], "outcome": OUTCOMES[tier], "tier": tier,
                    "direction": contest["direction"], "team": record.team_id,
                    "track": (record.academic_year, record.competition_id, record.cycle_id, sections.get(section, "")),
                    "stage_id": record.stage_id}


def evaluate(records, reviews, snapshot):
    entries, copies, tracks = [], defaultdict(list), defaultdict(list)
    for record in records:
        item = score_record(record, reviews[record.pk], snapshot)
        entries.append(item)
        if item["reason"] == "counted":
            copies[item["track"], item["stage_id"], item["team"]].append(item)
    for candidates in copies.values():
        # Conflicting protocol values must be resolved at the source before this stage can score.
        if len({(item["tier"], item["original"]["score"]) for item in candidates}) > 1:
            for item in candidates:
                item["reason"] = "conflicting"
            continue
        winner, *duplicates = candidates
        tracks[winner["track"]].append(winner)
        for item in duplicates:
            item.update(reason="duplicate", replaces=winner["id"])
    for candidates in tracks.values():
        winner, *earlier = sorted(candidates, key=lambda item: (-item["raw"], not item["date"],
            -(item["date"].toordinal() if item["date"] else 0), item["id"]))
        winner["amount"] = winner["raw"]
        for item in earlier:
            item.update(reason="cycle_max", replaces=winner["id"])
    return entries


def totals(entries):
    counted = [item for item in entries if item["amount"] is not None]
    return sum(item["amount"] for item in counted) if counted else None, len(counted)


def public_entry(item):
    private = {"team", "track", "tier", "stage_id"}
    return {key: value for key, value in item.items() if key not in private} | {
        "amount": points(item["amount"]), "raw": points(item["raw"]),
    }


def leaderboard(students, evaluated, year):
    rows = []
    for uid, name in students.items():
        entries = [item for item in evaluated[uid] if item["year"] == year]
        total, count = totals(entries)
        rows.append({"id": uid, "name": name, "total": total, "count": count, "excluded": len(entries) - count})
    rows.sort(key=lambda row: (row["total"] is None, -(row["total"] or 0), normalized(row["name"]), row["id"]))
    previous, rank = None, None
    for index, row in enumerate(rows, 1):
        if row["total"] != previous:
            rank = index
        row["rank"] = rank if row["total"] is not None else None
        previous = row["total"]
    return rows


def rule_data(rule):
    return {"code": rule.code, "title": rule.title, "published_at": rule.published_at}


def classify_scope(records, snapshot, contest, direction):
    return [record for record in records if (not contest or record.competition_id == contest) and (
        not direction or snapshot["competitions"].get(str(record.competition_id), {}).get("direction") == direction)]


def shares_with_basis(shares):
    latest = Attachment.objects.filter(achievement_id=OuterRef("achievement_id")).order_by("-added_revision")
    return shares.select_related("achievement__owner", "achievement__competition", "achievement__cycle", "achievement__stage",
                                 "achievement__team", "decision", "membership__group").defer("achievement__changes_draft",
                                 "achievement__declared_members").annotate(latest=Subquery(latest.values("added_revision")[:1])).order_by(
                                 "achievement__created_at", "achievement_id", "membership__group_id")


def read_ranking(request, *, student_id=None, personal=False):
    group_id = positive(request.GET.get("group")) if not personal else None
    selected_contest = positive(request.GET.get("competition"))
    direction = request.GET.get("direction", "")
    requested_year = positive(request.GET.get("year"), maximum=2099)
    if requested_year and requested_year < 2000:
        invalid({"year": "Вкажіть навчальний рік від 2000 до 2099."})
    memberships = teacher_memberships(request.user).filter(student__role=User.Role.STUDENT) if not personal else None
    groups = [] if personal else list(StudyGroup.objects.filter(owner=request.user, archived=False).order_by("name", "pk")
                                      .values("id", "name", "year"))
    if group_id and not any(group["id"] == group_id for group in groups):
        missing()
    if not personal:
        if group_id:
            memberships = memberships.filter(group_id=group_id)
        if student_id and not memberships.filter(student_id=student_id).exists():
            missing()
    else:
        student_id = request.user.pk

    active = ActiveRankingRule.objects.filter(pk=1).values_list("rule_id", flat=True)
    published = list(RankingRule.objects.filter(published_at__isnull=False).annotate(is_active=Exists(active.filter(rule_id=OuterRef("pk")))))
    rules = {rule.code: rule for rule in published}
    current = next((rule for rule in published if rule.is_active), None)
    selected = rules.get(request.GET.get("version")) if not personal and request.GET.get("version") else current
    alternative = rules.get(request.GET.get("compare")) if not personal and request.GET.get("compare") else None
    if not personal and (request.GET.get("version") and selected is None or request.GET.get("compare") and alternative is None):
        missing()
    if selected == alternative:
        alternative = None
    context = {"versions": [rule_data(rule) for rule in published] if not personal else [], "active": current.code if current else None,
               "version": rule_data(selected) if selected else None, "groups": groups}
    if selected is None:
        return JsonResponse(context)

    shares = matching_shares(request.user, group_id).filter(achievement__status=Status.SUBMITTED,
                                                           achievement__owner__role=User.Role.STUDENT)
    if student_id:
        shares = shares.filter(achievement__owner_id=student_id)
    records, reviews, students = {}, defaultdict(list), {}
    for share in shares_with_basis(shares):
        record = share.achievement
        record.latest_attachment = share.latest
        records[record.pk] = record
        reviews[record.pk].append(share)
        students[record.owner_id] = record.owner.full_name
    if personal:
        own_only = with_materials(Achievement.objects.filter(owner_id=student_id).exclude(pk__in=shares.values("achievement_id")))
        records.update({record.pk: record for record in own_only.select_related("competition", "cycle", "stage", "team").order_by("created_at", "pk")})
        students[student_id] = request.user.full_name

    years = {record.academic_year for record in records.values() if record.academic_year}
    if not personal:
        if student_id:
            years.update(memberships.filter(student_id=student_id).values_list("group__year", flat=True))
        else:
            years.update(group["year"] for group in groups if not group_id or group["id"] == group_id)
    today = timezone.localdate()
    current_year = today.year - (today.month < 9)
    year = requested_year or max(years, default=current_year)
    years.add(year)
    if not personal:
        year_owners = {record.owner_id for record in records.values() if record.academic_year == year}
        owners = memberships.filter(Q(group__year=year) | Q(student_id__in=year_owners))
        if student_id:
            owners = memberships.filter(student_id=student_id)
        students = dict(owners.values_list("student_id", "student__full_name"))
        if student_id and student_id not in students:
            missing()
    definition = selected.snapshot
    contests = {record.competition_id: record.competition.name for record in records.values() if record.competition_id}
    contests.update({int(key): item["name"] for key, item in definition["competitions"].items()})
    options = {"year": year, "years": sorted(years, reverse=True), "directions": definition["directions"],
               "competitions": [{"id": key, "name": name} for key, name in sorted(contests.items(), key=lambda item: normalized(item[1]))],
               "levels": [{"name": name, "base": definition["levels"][key]} for key, name in LEVELS.items()],
               "outcomes": [{"name": name, "factor": definition["factors"][key]} for key, name in OUTCOMES.items()]}
    if direction and direction not in definition["directions"]:
        invalid({"direction": "Обраного напряму немає у цій версії правил."})
    by_owner = defaultdict(list)
    for record in records.values():
        if record.owner_id in students:
            by_owner[record.owner_id].append(record)
    evaluated = {uid: evaluate(classify_scope(by_owner[uid], definition, selected_contest, direction), reviews, definition)
                 for uid in students}
    if student_id:
        entries = evaluated[student_id]
        chosen = [item for item in entries if item["year"] == year]
        total, count = totals(chosen)
        directions = []
        for key, label in definition["directions"].items():
            in_direction = [item for item in chosen if item.get("direction") == key]
            subtotal, number = totals(in_direction)
            directions.append({"name": label, "total": points(subtotal), "count": number,
                               "share": subtotal * 100 // total if subtotal is not None and total else 0,
                               "levels": sorted({item["level"] for item in in_direction if item["amount"] is not None})})
        timeline = []
        # Show missing seasons between observed years as gaps in the reconstruction.
        for season in range(min(years), max(years) + 1):
            items = [item for item in entries if item["year"] == season]
            subtotal, size = totals(items)
            timeline.append({"year": season, "total": points(subtotal), "count": size})
        shown = [*chosen, *(item for item in entries if item["year"] is None)]
        shown.sort(key=lambda item: (item["amount"] is None, not item["date"],
                                    -(item["date"].toordinal() if item["date"] else 0), item["id"]))
        return JsonResponse(context | options | {"student": students[student_id], "total": points(total), "count": count,
            "directions_profile": directions, "timeline": timeline, "timeline_kind": "reconstructed",
            "entries": [public_entry(item) for item in shown]})

    table = leaderboard(students, evaluated, year)
    comparisons = {}
    if alternative:
        # The selected lens defines the common set of records for a like-for-like comparison.
        other = {uid: evaluate(classify_scope(by_owner[uid], definition, selected_contest, direction), reviews, alternative.snapshot)
                 for uid in students}
        comparisons = {row["id"]: row for row in leaderboard(students, other, year)}
    teams = {item["team"] for entries in evaluated.values() for item in entries
             if item["year"] == year and item["amount"] is not None and item["team"]}
    page, window = pagination(len(table), positive(request.GET.get("page")) or 1)
    rows = []
    for row in table[window]:
        compare = comparisons.get(row["id"])
        rows.append(row | {"total": points(row["total"]), "compare": None if compare is None else {
            "total": points(compare["total"]), "rank": compare["rank"],
            "change": points(compare["total"] - row["total"]) if compare["total"] is not None and row["total"] is not None else None,
        }})
    return JsonResponse(context | options | {"rows": rows, "teams": len(teams), "ranked": sum(row["rank"] is not None for row in table),
                                           "alternative": rule_data(alternative) if alternative else None, **page})


@require_GET
@endpoint(User.Role.TEACHER)
def teacher_ranking(request, student_id=None):
    return read_ranking(request, student_id=student_id)


@require_GET
@endpoint(User.Role.STUDENT)
def personal_ranking(request):
    return read_ranking(request, personal=True)
