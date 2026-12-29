import re
from collections import Counter, defaultdict
from datetime import date

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from .api import ApiError, analysis_available, endpoint, invalid, json_body
from .models import AcademicProfile, Achievement, Opportunity, StudyGroup, User
from .outlook import outlook
from .portfolio import missing, teacher_memberships
from .ranking import confirmation, shares_with_basis
from .reports import fingerprint
from .review import matching_shares


TOPICS = {
    "code": ("Програмування", {"програмування", "інформатика", "олімпіада з інформатики"}),
    "design": ("Дизайн", {"дизайн", "графічний дизайн"}),
    "nature": ("Довкілля", {"довкілля", "екологія", "біологія"}),
    "research": ("Дослідження", {"дослідження", "ман", "наукові дослідження"}),
    "media": ("Медіа", {"медіа", "подкасти", "журналістика"}),
    "engineering": ("Інженерія", {"інженерія", "робототехніка", "конструювання"}),
    "arts": ("Мистецтво", {"мистецтво", "ілюстрація", "музика"}),
    "community": ("Громада", {"громада", "волонтерство", "учнівське самоврядування"}),
}
MIN_GROUP = 5
MONTHS = 8
MODEL_POOL = 12
ACTIVITY_FORMATS = {
    "Польова проба": "fieldwork", "Польова зустріч": "fieldwork", "Мініпроєкт": "project",
    "Спільний проєкт": "project", "Майстерня": "workshop", "Майстерня даних": "workshop",
    "Відкрита зустріч": "open_session", "Станції": "open_session", "Спринт": "sprint",
    "Гурток": "club", "Виставка": "exhibition",
}


def activity_ai():
    return settings.LOCAL_ANALYSIS_RELEASE in ("0.8-rc3", "0.8.1", "0.9.0", "0.9.1", "1.0.0", "1.0.1")


def enabled(request):
    if not analysis_available(request) or settings.LOCAL_ANALYSIS_RELEASE not in ("0.8-rc2", "0.8-rc3", "0.8.1", "0.9.0", "0.9.1", "1.0.0", "1.0.1"):
        missing()


def topic(value):
    normalized = " ".join(value.casefold().split())
    return next((key for key, (_, names) in TOPICS.items() if normalized in names), None)


def month_before(day, count):
    year, month = divmod(day.year * 12 + day.month - 1 - count, 12)
    return date(year, month + 1, 1)


def forecast(series):
    if len(series) < 7 or any(value is None for value in series):
        return None
    errors = [abs(current - previous) for previous, current in zip(series[2:-1], series[3:])]
    margin = max(errors)
    return {"value": series[-1], "low": max(0, series[-1] - margin), "high": series[-1] + margin,
            "checks": len(errors), "mae": round(sum(errors) / len(errors), 1)}


def confirmed_records(user, *, since, before, group=None, student=None):
    shares = matching_shares(user, group).filter(
        achievement__status=Achievement.Status.SUBMITTED, achievement__owner__role=User.Role.STUDENT,
        achievement__starts_on__gte=since, achievement__starts_on__lt=before,
    )
    if student is not None:
        shares = shares.filter(achievement__owner_id=student.pk)
    seen = set()
    for share in shares_with_basis(shares).select_related("achievement__competition__category").order_by(
        "-achievement__starts_on", "achievement_id", "membership__group_id"
    ):
        record = share.achievement
        if record.pk not in seen and confirmation(record, [share], share.latest)[0]:
            seen.add(record.pk)
            yield record, share.membership.group_id


def record_topic(record):
    return topic(record.competition.category.name) if record.competition_id else None


def catalogue_card(item, reason="", stated=False, recorded=None):
    return {"id": item.pk, "title": item.title, "format": item.format, "deadline": item.deadline,
            "starts_on": item.starts_on, "audience": item.audience, "available": item.available,
            "source": item.source, "conditions": item.conditions, "next_step": item.next_step, "reason": reason,
            "topics": [TOPICS[key][0] for key in item.tags if key in TOPICS],
            "stated_match": stated, "recorded_match": TOPICS[recorded][0] if recorded else None,
            "beginner": item.beginner, "verified": getattr(item, "verified_at", None) is not None}


def varied_pool(ranked):
    # Keep the best combined matches, then cover different interests, experience
    # and accessible formats before spending the remaining slots on near copies.
    pool, remaining = ranked[:3], ranked[3:]

    def features(row):
        card = row[3]
        tags = {(kind, tag) for kind in ("declared", "recorded", "explore") for tag in card[kind]}
        return tags | {("format", card["format"]), ("beginner", card["beginner"])}

    covered = set().union(*(features(row) for row in pool))
    while remaining and len(pool) < MODEL_POOL:
        index = max(range(len(remaining)), key=lambda i: len(features(remaining[i]) - covered))
        item = remaining.pop(index)
        pool.append(item)
        covered.update(features(item))
    return pool


def eligible_grade(item, grade):
    if item.min_grade is None and item.max_grade is None:
        return True
    # Do not extract a number embedded in an unrelated profile field or age.
    found = re.fullmatch(r"(1[0-2]|[1-9])(?:[ -]?[а-яіїєґ])?(?: клас)?", (grade or "").casefold().strip())
    if not found:
        return False
    low = item.min_grade if item.min_grade is not None else 1
    high = item.max_grade if item.max_grade is not None else 12
    return 1 <= low <= int(found[1]) <= high <= 12


def recommend(user, audience, today, declared, experience, focus, grade=None):
    candidates = Opportunity.objects.filter(
        teacher=user, audience=audience, verified_at__isnull=False, verified_at__date__lte=today,
        available=True, deadline__gte=today, starts_on__gte=today, deadline__lte=F("starts_on"),
    ).order_by("deadline", "pk")
    ranked = []
    for item in candidates:
        if not eligible_grade(item, grade):
            continue
        tags = set(item.tags) & TOPICS.keys()
        if focus and focus not in tags:
            continue
        explicit = sorted(tags & declared)
        observed = sorted(tags & experience)
        untried = sorted(set(explicit) - experience) if audience == "student" else []
        if explicit:
            label = "Задекларований інтерес" if audience == "student" else "Спільний задекларований напрям"
            reason = f"{label} · {TOPICS[(untried or explicit)[0]][0]}"
        elif observed:
            reason = f"Напрям підтверджених записів · {TOPICS[observed[0]][0]}"
        elif focus:
            reason = f"Обраний для перегляду напрям · {TOPICS[focus][0]}"
        elif item.beginner and not tags:
            reason = "Відкрита проба з початковим порогом"
        else:
            continue
        weight = 4 * len(explicit) + 2 * len(observed) + 3 * len(untried)
        card = catalogue_card(item, reason, bool(explicit), observed[0] if observed else None)
        if item.min_grade is not None or item.max_grade is not None:
            card["conditions"] = f"Класи {item.min_grade or 1}–{item.max_grade or 12}. " + card["conditions"]
        signals = {"id": item.pk, "topics": sorted(tags), "declared": explicit, "recorded": observed, "explore": untried,
                   "format": ACTIVITY_FORMATS.get(item.format, "other"), "beginner": item.beginner,
                   "days": min((item.deadline - today).days, 60)}
        ranked.append((weight, item, card, signals))

    ranked.sort(key=lambda candidate: (-candidate[0], candidate[1].deadline, candidate[1].pk))
    if not focus and ranked and ranked[0][0] > 0:
        ranked = [candidate for candidate in ranked if candidate[0] > 0]
    selected = varied_pool(ranked) if settings.LOCAL_ANALYSIS_RELEASE in ("0.8.1", "0.9.0", "0.9.1", "1.0.0", "1.0.1") else ranked[:MODEL_POOL]
    pool = sorted(selected, key=lambda row: fingerprint([row[1].pk])) if activity_ai() else []
    picked, formats = [], set()
    while ranked and len(picked) < 3:
        best = ranked[0][0]
        # A weaker format may diversify tied matches, while interest matches stay first.
        position = next((index for index, candidate in enumerate(ranked)
                         if candidate[0] == best and candidate[1].format not in formats), 0)
        _, item, card, _ = ranked.pop(position)
        picked.append(card)
        formats.add(item.format)
    return picked, [row[2] for row in pool], [row[3] for row in pool]


def student_overview(user, identifier, today, focus):
    members = teacher_memberships(user).filter(student_id=identifier)
    student = User.objects.filter(pk=identifier, pk__in=members.values("student_id"), role=User.Role.STUDENT).first()
    if student is None:
        missing()
    profile = AcademicProfile.objects.filter(student=student).first()
    season = date(today.year - (today.month < 9), 9, 1)
    records = list(confirmed_records(user, since=season, before=date.fromordinal(today.toordinal() + 1), student=student))
    interests = profile.interests if profile else []
    observed = Counter(key for record, _ in records if (key := record_topic(record)))
    stated = {key for value in interests if (key := topic(value))}
    activities, candidates, choices = recommend(user, "student", today, stated, set(observed), focus, profile.grade if profile else None)
    events = [{"id": str(item.pk), "group": group, "date": item.starts_on,
               "title": item.competition.name if item.competition_id else item.competition_proposal or "Досягнення",
               "theme": TOPICS[key][0] if (key := record_topic(item)) else "Поза напрямами каталогу"}
              for item, group in records]
    tried = [{"name": TOPICS[key][0], "count": count} for key, count in observed.most_common()]
    missing_topics = [TOPICS[key][0] for key in sorted(stated - observed.keys())]
    result = {"kind": "student", "small": False, "since": season, "events": events, "themes": tried,
              "interests": interests, "gaps": missing_topics, "opportunities": activities}
    if settings.LOCAL_ANALYSIS_RELEASE in ("0.8.1", "0.9.0", "0.9.1", "1.0.0", "1.0.1"):
        # Null denotes an incomplete window at the start of the academic year.
        ages = [(today - record.starts_on).days for record, _ in records]
        windows = [sum(n * 30 <= age < (n + 1) * 30 for age in ages)
                   if (today - season).days >= (n + 1) * 30 - 1 else None for n in (2, 1, 0)]
        result["facts"] = {
            "season_records": [len(records)], "thirty_day_windows": windows,
            "interests_without_records": [len(missing_topics)],
            **{key: [int(key in stated), observed[key]] for key in sorted(stated | observed.keys())},
        }
    signals = {"evidence": min(len(events), 12), "explore": min(len(missing_topics), 12),
               "options": len(activities)}
    return result, signals, list(members.order_by("pk").values_list("pk", flat=True)), candidates, choices


def group_overview(user, identifier, today, focus):
    group = StudyGroup.objects.filter(pk=identifier, owner=user, archived=False).first()
    if group is None:
        missing()
    members = teacher_memberships(user).filter(group=group).order_by("pk")
    member_ids = list(members.values_list("pk", flat=True))
    cohort = len(member_ids)
    if cohort < MIN_GROUP:
        return {"kind": "group", "small": True}, {}, member_ids, [], []

    months = [month_before(today, count) for count in range(MONTHS, 0, -1)]
    records = list(confirmed_records(user, since=months[0], before=today.replace(day=1), group=group.pk))
    monthly, participants, themed = Counter(), defaultdict(set), defaultdict(set)
    for record, _ in records:
        period = record.starts_on.replace(day=1)
        monthly[period] += 1
        participants[period].add(record.owner_id)
        if key := record_topic(record):
            themed[key].add(record.owner_id)

    def publish(size):
        return size >= MIN_GROUP and cohort - size >= MIN_GROUP

    series = [{"month": month, "count": monthly[month] if publish(len(participants[month])) else None}
              for month in months]
    supported = {key for key, pupils in themed.items() if publish(len(pupils))}
    themes = [{"name": TOPICS[key][0], "count": len(themed[key])} for key in sorted(supported)]
    counts = Counter()
    for interests in AcademicProfile.objects.filter(student_id__in=members.values("student_id")).values_list("interests", flat=True):
        counts.update({key for value in interests if (key := topic(value))})
    declared = {key for key, count in counts.items() if publish(count)}
    activities, candidates, choices = recommend(user, "group", today, declared, supported, focus)
    values = [point["count"] for point in series]
    plan = None if settings.LOCAL_ANALYSIS_RELEASE in ("0.8.1", "0.9.0", "0.9.1", "1.0.0", "1.0.1") else forecast(values)
    if plan is not None:
        plan["month"] = today.replace(day=1)
    total_participants = len(set().union(*participants.values()))
    result = {"kind": "group", "small": False, "since": months[0], "series": series, "themes": themes,
              "interests": [TOPICS[key][0] for key in sorted(declared)],
              "plan": plan, "coverage": f"{total_participants // 5 * 5}–{total_participants // 5 * 5 + 4}"
              if publish(total_participants) else None, "opportunities": activities}
    if settings.LOCAL_ANALYSIS_RELEASE in ("0.8.1", "0.9.0", "0.9.1", "1.0.0", "1.0.1"):
        projections = outlook(values)
        facts = {"monthly_records": values,
                 **{key: [1 if key in declared else None, len(themed[key]) if key in supported else None]
                    for key in sorted(declared | supported)}}
        for offset, item in enumerate(projections):
            if settings.LOCAL_ANALYSIS_RELEASE == "0.8.1":
                item.pop("equal", None)
            item["month"] = month_before(today, -offset)
            facts[("current_month", "next_month", "following_month")[offset]] = [
                item["low"], item["value"], item["high"], item["checks"]]
        if projections:
            facts["recent_vs_previous"] = [sum(values[-6:-3]), sum(values[-3:])]
        result.update(plan=projections[0] if projections else None, projections=projections, facts=facts)
    signals = {"evidence": sum(point["count"] is not None for point in series),
               "plan": int(result["plan"] is not None), "options": len(activities)}
    return result, signals, member_ids, candidates, choices


def snapshot(request, kind, identifier):
    enabled(request)
    focus = request.GET.get("focus", "")
    topics = TOPICS if activity_ai() else dict(list(TOPICS.items())[:4])
    if focus and focus not in topics:
        invalid({"focus": "Оберіть напрям із переліку."})
    today = timezone.localdate()
    builder = {"student": student_overview, "group": group_overview}.get(kind)
    if builder is None:
        missing()
    result, signals, members, candidates, choices = builder(request.user, identifier, today, focus)
    result["focus_options"] = [{"id": key, "name": label} for key, (label, _) in topics.items()]
    if activity_ai() and not result["small"]:
        result["candidates"] = candidates
    scope = fingerprint([str(settings.DATABASES["default"]["NAME"]), request.user.pk, kind, identifier, focus, members])
    digest = fingerprint([today, result, signals, choices] if activity_ai() else [today, result, signals])
    evidence = {"scope": scope, "digest": digest, "signals": signals}
    if activity_ai():
        evidence["choices"] = choices
    if "facts" in result:
        evidence["facts"] = result["facts"]
    return result, evidence


@require_GET
@endpoint(User.Role.TEACHER)
@transaction.atomic
def overview(request, kind, identifier):
    result, evidence = snapshot(request, kind, identifier)
    return JsonResponse(result | {"digest": evidence["digest"]})


@require_GET
@endpoint(User.Role.TEACHER)
@transaction.atomic
def evidence(request, kind, identifier):
    return JsonResponse(snapshot(request, kind, identifier)[1])


def review_card(item):
    card = catalogue_card(item)
    card.update(min_grade=item.min_grade, max_grade=item.max_grade)
    card["revision"] = fingerprint([card, item.verified_at])
    return card


@require_GET
@endpoint(User.Role.TEACHER)
def catalogue(request):
    enabled(request)
    return JsonResponse({"items": [review_card(item) for item in
                                  Opportunity.objects.filter(teacher=request.user).order_by("deadline", "pk")]})


@require_POST
@endpoint(User.Role.TEACHER)
@transaction.atomic
def verify_opportunity(request, pk):
    enabled(request)
    data = json_body(request)
    verified = data.get("verified")
    if not isinstance(verified, bool):
        invalid({"verified": "Оберіть стан підтвердження."})
    item = Opportunity.objects.select_for_update().filter(pk=pk, teacher=request.user).first()
    if item is None:
        missing()
    if settings.LOCAL_ANALYSIS_RELEASE in ("1.0.0", "1.0.1") and data.get("revision") != review_card(item)["revision"]:
        raise ApiError("conflict", "Картка змінилася. Оновіть каталог і перечитайте умови.", 409)
    item.verified_at = timezone.now() if verified else None
    item.save(update_fields=["verified_at"])
    return JsonResponse(review_card(item))
