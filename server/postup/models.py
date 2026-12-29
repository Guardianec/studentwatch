import uuid

from .vault import PrivateJSON, PrivateText, document_context, seal, unseal

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import models, transaction


class User(AbstractUser):
    REQUIRED_FIELDS = []

    class Role(models.TextChoices):
        STUDENT = "student", "Учень"
        TEACHER = "teacher", "Учитель"

    first_name = PrivateText("Ім’я", max_length=150, blank=True)
    last_name = PrivateText("Прізвище", max_length=150, blank=True)
    email = PrivateText("Електронна адреса", max_length=254, blank=True)
    full_name = PrivateText("ПІБ", max_length=120)
    role = models.CharField("Роль", max_length=7, choices=Role, default=Role.STUDENT)

    def clean(self):
        super().clean()
        self.username = self.username.strip().lower()


class StudyGroup(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="study_groups")
    name = models.CharField(max_length=100)
    year = models.PositiveSmallIntegerField()
    description = PrivateText(max_length=500, blank=True)
    archived = models.BooleanField(default=False)
    invite_seed = PrivateText(max_length=32, blank=True)
    invite_digest = models.CharField(max_length=64, null=True, unique=True)
    invite_expires_at = models.DateTimeField(null=True)


class Membership(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Очікує підтвердження"
        APPROVED = "approved", "Підтверджено"
        REJECTED = "rejected", "Відхилено"
        REMOVED = "removed", "Членство завершено"

    group = models.ForeignKey(StudyGroup, on_delete=models.CASCADE, related_name="memberships")
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="memberships")
    status = models.CharField(max_length=8, choices=Status, default=Status.PENDING)
    requested_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["group", "student"], name="one_membership_per_group")]


class RateBucket(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    expires_at = models.DateTimeField(db_index=True)
    count = models.PositiveIntegerField(default=0)


class ReleaseApproval(models.Model):
    teacher = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    version = models.CharField("Версія", max_length=32)
    approved_at = models.DateTimeField("Дата підтвердження", auto_now_add=True)

    class Meta:
        verbose_name = "Підтвердження версії"
        verbose_name_plural = "Підтвердження версій"
        constraints = [models.UniqueConstraint(fields=["teacher", "version"], name="one_approval_per_release")]


class AcademicProfile(models.Model):
    student = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="academic_profile")
    school = PrivateText(max_length=160, blank=True)
    grade = PrivateText(max_length=40, blank=True)
    share_location_links = models.BooleanField(default=False)
    locality = PrivateText(max_length=100, blank=True)
    interests = PrivateJSON(default=list, blank=True)
    about = PrivateText(max_length=800, blank=True)
    goals = PrivateText(max_length=800, blank=True)
    skills = PrivateText(max_length=500, blank=True)
    links = PrivateJSON(default=list, blank=True)
    revision = models.PositiveIntegerField(default=0)


class Opportunity(models.Model):
    class Meta:
        verbose_name = "активність"
        verbose_name_plural = "активності"

    def __str__(self):
        return self.title

    teacher = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    title = models.CharField(max_length=140)
    format = models.CharField(max_length=40)
    audience = models.CharField(max_length=12)
    tags = models.JSONField(default=list)
    starts_on = models.DateField()
    deadline = models.DateField()
    available = models.BooleanField(default=True)
    beginner = models.BooleanField(default=False)
    conditions = models.CharField(max_length=240)
    next_step = models.CharField(max_length=240)
    source = models.CharField(max_length=160)
    verified_at = models.DateTimeField(null=True, blank=True)
    min_grade = models.PositiveSmallIntegerField(null=True, blank=True)
    max_grade = models.PositiveSmallIntegerField(null=True, blank=True)


class CompetitionCategory(models.Model):
    slug = models.SlugField(unique=True)
    name = models.CharField(max_length=120)

    def __str__(self):
        return self.name


class Competition(models.Model):
    slug = models.SlugField(unique=True)
    category = models.ForeignKey(CompetitionCategory, on_delete=models.PROTECT, related_name="competitions")
    name = models.CharField(max_length=160)
    asks_topic = models.BooleanField(default=False)
    team_by_default = models.BooleanField(default=False)

    def __str__(self):
        return self.name


class CompetitionCycle(models.Model):
    competition = models.ForeignKey(Competition, on_delete=models.PROTECT, related_name="cycles")
    season = models.CharField(max_length=40)
    starts_on = models.DateField(null=True, blank=True)
    ends_on = models.DateField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["competition", "season"], name="one_cycle_per_season")]

    def __str__(self):
        return f"{self.competition} · {self.season}"


class CompetitionStage(models.Model):
    cycle = models.ForeignKey(CompetitionCycle, on_delete=models.PROTECT, related_name="stages")
    name = models.CharField(max_length=120)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["cycle", "name"], name="one_stage_name_per_cycle")]

    def __str__(self):
        return f"{self.cycle} · {self.name}"


class TeamParticipation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = PrivateText(max_length=120)
    # Snapshot of the common contest and original result, selected by an authorized reviewer.
    result = PrivateJSON()
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class Achievement(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Чернетка"
        SUBMITTED = "submitted", "На перевірці"
        VERIFIED = "verified", "Підтверджено"
        CLARIFY = "clarify", "Потребує уточнення"
        REJECTED = "rejected", "Відхилено"

    class Participation(models.TextChoices):
        SOLO = "solo", "Індивідуальна"
        TEAM = "team", "Командна"

    class Result(models.TextChoices):
        PARTICIPATED = "participated", "Участь"
        AWARD = "award", "Нагорода"
        PLACEMENT = "placement", "Місце"
        OTHER = "other", "Інший результат"

    class Evidence(models.TextChoices):
        UNSPECIFIED = "", "Не зазначено"
        LATER = "later", "Додам пізніше"
        NOT_ISSUED = "not_issued", "Документ не видавався"
        LINK = "link", "Є посилання на результати"

    id = models.UUIDField(primary_key=True, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="achievements")
    competition = models.ForeignKey(Competition, null=True, blank=True, on_delete=models.PROTECT)
    cycle = models.ForeignKey(CompetitionCycle, null=True, blank=True, on_delete=models.PROTECT)
    stage = models.ForeignKey(CompetitionStage, null=True, blank=True, on_delete=models.PROTECT)
    competition_proposal = models.CharField(max_length=160, blank=True)
    season_proposal = models.CharField(max_length=40, blank=True)
    stage_proposal = models.CharField(max_length=120, blank=True)
    section = models.CharField(max_length=120, blank=True)
    topic = PrivateText(max_length=200, blank=True)
    starts_on = models.DateField(null=True, blank=True)
    ends_on = models.DateField(null=True, blank=True)
    academic_year = models.PositiveSmallIntegerField(null=True, blank=True)
    school = PrivateText(max_length=160, blank=True)
    grade = PrivateText(max_length=40, blank=True)
    participation = models.CharField(max_length=4, choices=Participation, default=Participation.SOLO)
    declared_team = PrivateText(max_length=120, blank=True)
    declared_members = PrivateText(max_length=500, blank=True)
    team = models.ForeignKey(TeamParticipation, null=True, blank=True, on_delete=models.PROTECT, related_name="records")
    result_kind = models.CharField(max_length=12, choices=Result, default=Result.PARTICIPATED)
    award = models.CharField(max_length=120, blank=True)
    placement = models.CharField(max_length=80, blank=True)
    score = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    description = PrivateText(max_length=1200, blank=True)
    results_url = PrivateText(max_length=500, blank=True)
    evidence = models.CharField(max_length=10, choices=Evidence, blank=True)
    status = models.CharField(max_length=9, choices=Status, default=Status.DRAFT)
    revision = models.PositiveIntegerField(default=1)
    version = models.PositiveIntegerField(default=0)
    submission_count = models.PositiveIntegerField(default=0)
    materials_revision = models.PositiveIntegerField(default=0)
    link_revision = models.PositiveIntegerField(default=0)
    changes_draft = PrivateJSON(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["owner", "status", "-updated_at"])]

    def __str__(self):
        return str(self.pk)

    def shared_result(self):
        return {
            "competition": str(self.competition) if self.competition_id else self.competition_proposal,
            "season": self.cycle.season if self.cycle_id else self.season_proposal,
            "stage": self.stage.name if self.stage_id else self.stage_proposal,
            "section": self.section,
            "kind": self.result_kind,
            "award": self.award,
            "placement": self.placement,
            "score": str(self.score) if self.score is not None else None,
        }

    def team_context(self):
        return (self.competition_id, self.cycle_id, self.stage_id, self.competition_proposal,
                self.season_proposal, self.stage_proposal, self.section, self.declared_team.casefold())


class AchievementShare(models.Model):
    achievement = models.ForeignKey(Achievement, on_delete=models.CASCADE, related_name="shares")
    membership = models.ForeignKey(Membership, on_delete=models.CASCADE, related_name="achievement_shares")
    status = models.CharField(max_length=9, choices=Achievement.Status, default=Achievement.Status.SUBMITTED)
    revision = models.PositiveIntegerField(default=1)
    first_version = models.PositiveIntegerField(default=1)
    submitted_at = models.DateTimeField(null=True, db_index=True)
    seen_materials = models.PositiveIntegerField(default=0)
    decision = models.ForeignKey("AchievementEvent", null=True, blank=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["achievement", "membership"], name="one_share_per_membership")]


class Attachment(models.Model):
    id = models.UUIDField(primary_key=True, editable=False)
    achievement = models.ForeignKey(Achievement, on_delete=models.CASCADE, related_name="attachments")
    filename = PrivateText(max_length=160)
    content_type = models.CharField(max_length=24)
    size = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)
    added_revision = models.PositiveIntegerField(default=0)


class AttachmentContent(models.Model):
    attachment = models.OneToOneField(Attachment, primary_key=True, on_delete=models.CASCADE, related_name="content")
    payload = models.BinaryField(db_column="data")

    @property
    def data(self):
        return unseal(document_context(self.pk), self.payload)

    @data.setter
    def data(self, raw):
        if self.pk is None:
            raise ValueError("Missing attachment ID")
        self.payload = seal(document_context(self.pk), bytes(raw))


class AchievementEvent(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    achievement_id = models.UUIDField(db_index=True)
    action = models.CharField(max_length=24)
    attachment_id = models.UUIDField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    version = models.PositiveIntegerField(default=0)
    group = models.ForeignKey(StudyGroup, null=True, on_delete=models.SET_NULL, related_name="+")
    request_id = models.UUIDField(null=True, unique=True)
    details = PrivateJSON(default=dict, blank=True)
    read_at = models.DateTimeField(null=True)


class RankingRule(models.Model):
    code = models.SlugField("Версія", max_length=40, unique=True)
    title = models.CharField("Назва", max_length=120)
    definition = models.JSONField("Правила", blank=True, default=dict)
    snapshot = models.JSONField(editable=False, null=True)
    published_at = models.DateTimeField("Опубліковано", editable=False, null=True)

    class Meta:
        verbose_name = "Версія рейтингу"
        verbose_name_plural = "Версії рейтингу"
        ordering = ["-published_at", "code"]
        constraints = [models.CheckConstraint(condition=(
            models.Q(published_at__isnull=True, snapshot__isnull=True)
            | models.Q(published_at__isnull=False, snapshot__isnull=False)
        ), name="ranking_publication_has_snapshot")]

    def __str__(self):
        return f"{self.code} · {self.title}"

    def require_draft(self):
        if self.pk and type(self).objects.select_for_update().filter(pk=self.pk, published_at__isnull=False).first():
            raise ValidationError("Опубліковані правила незмінні.")

    @transaction.atomic
    def save(self, *args, **kwargs):
        self.require_draft()
        return super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        self.require_draft()
        return super().delete(*args, **kwargs)


class ActiveRankingRule(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    rule = models.ForeignKey(RankingRule, on_delete=models.PROTECT)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(id=1), name="one_active_ranking_rule")]

class VaultProbe(models.Model):
    marker = PrivateText()


class SecondFactor(models.Model):
    user = models.OneToOneField(User, primary_key=True, on_delete=models.CASCADE)
    secret = PrivateText()
    recovery = PrivateJSON(default=list)
    last_counter = models.BigIntegerField(default=-1)
    enabled_at = models.DateTimeField()


class LoginSession(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    session_key = models.CharField(max_length=40, unique=True)
    started_at = models.DateTimeField(auto_now_add=True)
    client = models.CharField(max_length=16)


class AccessEvent(models.Model):
    class Meta:
        verbose_name = "подія доступу"
        verbose_name_plural = "Журнал доступу"

    at = models.DateTimeField(auto_now_add=True, db_index=True)
    actor = models.PositiveBigIntegerField(null=True)
    action = models.CharField(max_length=96)
    target = models.CharField(max_length=128, blank=True)
    status = models.PositiveSmallIntegerField()
