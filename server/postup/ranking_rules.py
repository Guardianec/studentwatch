import re
import unicodedata

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import ActiveRankingRule, Competition, CompetitionStage, RankingRule

LEVELS = {"school": "Шкільний", "city": "Міський", "region": "Обласний",
          "national": "Всеукраїнський", "international": "Міжнародний"}
OUTCOMES = {"first": "I ступінь / місце", "second": "II ступінь / місце", "third": "III ступінь / місце",
            "distinction": "Відзнака", "participated": "Участь"}


def starter_definition():
    return {
        "levels": dict(zip(LEVELS, (10, 25, 50, 100, 180))),
        "factors": dict(zip(OUTCOMES, (100, 80, 65, 40, 15))),
        "awards": {"Диплом I ступеня": "first", "Диплом II ступеня": "second",
                   "Диплом III ступеня": "third", "Фіналіст": "distinction"},
        "placements": {"1": "first", "2": "second", "3": "third", "I місце": "first",
                       "II місце": "second", "III місце": "third"},
        "directions": {"informatics": "Інформатика", "research": "Дослідження", "physics": "Фізика"},
        "competitions": {},
        "stages": {},
    }


def normalized(label):
    return " ".join(unicodedata.normalize("NFKC", label).casefold().split())


def require(condition, message):
    if not condition:
        raise ValidationError(message)


def mapping(value, field, *, minimum=0):
    require(isinstance(value, dict) and minimum <= len(value) <= 3000, f"Перевірте об’єкт «{field}».")
    return value


def keys(value, expected, field):
    require(set(mapping(value, field)) == set(expected), f"Поля «{field}»: {', '.join(expected)}.")


def labels(value, field, max_length=120):
    for key in value:
        require(bool(normalized(key)) and len(key) <= max_length, f"Перевірте ключі «{field}».")
    require(len({normalized(key) for key in value}) == len(value), f"Неоднозначні назви у «{field}».")
    return value


def id_keys(value, field):
    require(all(re.fullmatch(r"[1-9][0-9]{0,14}", key) for key in value), f"Вкажіть ідентифікатори в «{field}».")
    return [int(key) for key in value]


def compile_definition(definition):
    keys(definition, ("levels", "factors", "awards", "placements", "directions", "competitions", "stages"), "правила")
    for field, choices, maximum in (("levels", LEVELS, 10000), ("factors", OUTCOMES, 100)):
        value = definition[field]
        keys(value, choices, field)
        require(all(type(n) is int and 1 <= n <= maximum for n in value.values()),
                f"«{field}» приймає цілі числа від 1 до {maximum}.")
    aliases = {}
    for field in ("awards", "placements"):
        value = labels(mapping(definition[field], field), field)
        require(all(isinstance(tier, str) and tier in OUTCOMES for tier in value.values()), f"Невідома нагорода в «{field}».")
        aliases[field] = {normalized(key): tier for key, tier in value.items()}
    directions = mapping(definition["directions"], "directions", minimum=1)
    require(all(re.fullmatch(r"[a-z][a-z0-9-]{0,39}", code) and isinstance(label, str)
                and 0 < len(label.strip()) <= 120 for code, label in directions.items()), "Перевірте назви напрямів.")
    require(len({normalized(label) for label in directions.values()}) == len(directions), "Назви напрямів мають відрізнятися.")
    contests = mapping(definition["competitions"], "competitions", minimum=1)
    catalogue = Competition.objects.in_bulk(id_keys(contests, "competitions"))
    compiled = {}
    for key, entry in contests.items():
        keys(entry, ("direction", "participation", "sections"), f"competitions.{key}")
        require(int(key) in catalogue, f"Конкурс {key} відсутній у довіднику.")
        require(isinstance(entry["direction"], str) and entry["direction"] in directions, f"Невідомий напрям конкурсу {key}.")
        require(entry["participation"] in ("solo", "team"), f"Перевірте вид участі конкурсу {key}.")
        sections = labels(mapping(entry["sections"], f"sections.{key}"), f"sections.{key}")
        require(all(isinstance(label, str) and 0 < len(label.strip()) <= 120 for label in sections.values()),
                f"Перевірте назви секцій конкурсу {key}.")
        compiled[key] = {**entry, "name": catalogue[int(key)].name,
                         "sections": {normalized(alias): normalized(label) for alias, label in sections.items()}}
    stages = mapping(definition["stages"], "stages", minimum=1)
    catalogue_stages = CompetitionStage.objects.select_related("cycle").in_bulk(id_keys(stages, "stages"))
    mapped_stages, years = {}, {}
    for key, entry in stages.items():
        keys(entry, ("level", "year"), f"stages.{key}")
        stage = catalogue_stages.get(int(key))
        require(stage is not None and str(stage.cycle.competition_id) in compiled, f"Етап {key} має належати зіставленому конкурсу.")
        year = entry["year"]
        require(type(year) is int and 2000 <= year <= 2099, f"Перевірте навчальний рік етапу {key}.")
        require(isinstance(entry["level"], str) and entry["level"] in LEVELS, f"Невідомий рівень етапу {key}.")
        require(years.setdefault(stage.cycle_id, year) == year, f"Етапи циклу {stage.cycle_id} мають належати одному року.")
        mapped_stages[key] = {**entry, "name": stage.name, "cycle": stage.cycle_id,
                              "season": stage.cycle.season, "competition": stage.cycle.competition_id}
    return {**definition, **aliases, "competitions": compiled, "stages": mapped_stages}


@transaction.atomic
def publish(rule_id):
    rule = RankingRule.objects.select_for_update().get(pk=rule_id)
    require(rule.published_at is None, "Версію вже опубліковано.")
    rule.snapshot = compile_definition(rule.definition)
    rule.published_at = timezone.now()
    rule.save(update_fields=["snapshot", "published_at"])
    return rule


@transaction.atomic
def activate(rule_id):
    rule = RankingRule.objects.get(pk=rule_id)
    require(rule.published_at is not None, "Спершу опублікуйте правила.")
    ActiveRankingRule.objects.update_or_create(pk=1, defaults={"rule": rule})


def points(value):
    if value is None:
        return None
    whole, fraction = divmod(abs(value), 100)
    return f"{'-' if value < 0 else ''}{whole}.{fraction:02d}"
