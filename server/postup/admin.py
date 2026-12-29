import json

from django import forms
from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin
from django.contrib.admin.forms import AdminAuthenticationForm

from .security import AccessEvent, factor_error, end_sessions, invite, privileged, SecondFactor
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.template.response import TemplateResponse

from .insights import ACTIVITY_FORMATS, TOPICS
from .models import (
    Achievement, ActiveRankingRule, Competition, CompetitionCategory, CompetitionCycle, CompetitionStage,
    Opportunity, RankingRule, ReleaseApproval,
    TeamParticipation, User,
)
from .portfolio import duplicate_key, event, reset_reviews, update_record
from .ranking_rules import LEVELS, OUTCOMES, activate, compile_definition, points, publish, starter_definition


class SecureAdminLogin(AdminAuthenticationForm):
    otp = forms.CharField(required=False, max_length=40, label="Код застосунку або резервний код",
                          widget=forms.PasswordInput(attrs={"autocomplete": "one-time-code"}))

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        self.request.audit_actor = user.pk
        message = factor_error(self.request, user, self.cleaned_data.get("otp"))
        if message:
            raise ValidationError(message)


admin.site.login_form = SecureAdminLogin
admin.site.login_template = "admin/secure_login.html"


@admin.register(AccessEvent)
class AccessAdmin(admin.ModelAdmin):
    list_display = ("when", "who", "operation", "object_id_label", "response")
    search_help_text = "Номер користувача або ідентифікатор запису"

    @admin.display(description="Дата й час", ordering="at")
    def when(self, obj):
        return obj.at

    @admin.display(description="Користувач", ordering="actor")
    def who(self, obj):
        return obj.actor

    @admin.display(description="Дія")
    def operation(self, obj):
        return obj.action

    @admin.display(description="Запис")
    def object_id_label(self, obj):
        return obj.target

    @admin.display(description="Код відповіді")
    def response(self, obj):
        return obj.status
    ordering = ("-at",)
    search_fields = ("=actor", "target")

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class OpportunityForm(forms.ModelForm):
    format = forms.ChoiceField(label="Формат", choices=[(name, name) for name in ACTIVITY_FORMATS])
    tags = forms.MultipleChoiceField(label="Напрями", widget=forms.CheckboxSelectMultiple,
                                     choices=[(key, item[0]) for key, item in TOPICS.items()])
    audience = forms.ChoiceField(label="Для кого", choices=[("student", "Учень"), ("group", "Група")])

    class Meta:
        model = Opportunity
        exclude = ("verified_at",)
        labels = {"teacher": "Учитель", "title": "Назва", "starts_on": "Початок", "deadline": "Завершення набору",
                  "available": "Набір відкрито", "beginner": "Для початківців", "conditions": "Умови",
                  "next_step": "Наступний крок", "source": "Джерело", "min_grade": "Від класу", "max_grade": "До класу"}
        help_texts = {"source": "Вкажіть джерело для перевірки без особистих даних. Після зміни умов учитель має підтвердити картку знову."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["teacher"].queryset = User.objects.filter(role=User.Role.TEACHER, is_active=True, is_staff=False)

    def clean(self):
        data = super().clean()
        if data.get("deadline") and data.get("starts_on") and data["deadline"] > data["starts_on"]:
            self.add_error("deadline", "Завершіть набір до початку активності або того самого дня.")
        low, high = data.get("min_grade"), data.get("max_grade")
        if low is not None or high is not None:
            if data.get("audience") == "group":
                self.add_error("min_grade", "Для цілої групи залиште обидва поля класу порожніми.")
            elif not 1 <= (1 if low is None else low) <= (12 if high is None else high) <= 12:
                self.add_error("min_grade", "Вкажіть класи від 1 до 12 у порядку зростання.")
        return data

    def save(self, commit=True):
        if self.has_changed():
            self.instance.verified_at = None
        return super().save(commit)


@admin.register(Opportunity)
class OpportunityAdmin(admin.ModelAdmin):
    form = OpportunityForm
    list_display = ("activity", "owner", "until", "verified")
    search_fields = ("title", "teacher__username")
    list_select_related = ("teacher",)

    @admin.display(description="Активність", ordering="title")
    def activity(self, obj):
        return obj.title

    @admin.display(description="Учитель", ordering="teacher__username")
    def owner(self, obj):
        return obj.teacher

    @admin.display(description="Набір до", ordering="deadline")
    def until(self, obj):
        return obj.deadline

    @admin.display(description="Перевірено", boolean=True)
    def verified(self, obj):
        return obj.verified_at is not None


@admin.register(User)
class PostupUserAdmin(UserAdmin):
    actions = ["revoke_sessions", "issue_invitation"]

    @admin.action(description="Показати запрошення для підключення другого фактора", permissions=["change"])
    def issue_invitation(self, request, queryset):
        user = queryset.first()
        if not request.user.is_superuser or queryset.count() != 1 or not user.is_active or not privileged(user) or (
                SecondFactor.objects.filter(user=user).exists()):
            self.message_user(request, "Оберіть одного активного вчителя чи адміністратора без другого фактора. "
                                       "Видавати запрошення може лише головний адміністратор.", messages.ERROR)
            return
        AccessEvent.objects.create(actor=request.user.pk, action="operator_invite", target=str(user.pk), status=200)
        return TemplateResponse(request, "admin/factor_invitation.html", self.admin_site.each_context(request) | {
            "title": "Підключення другого фактора", "recipient": user.username, "grant": invite(user)},
            headers={"Cache-Control": "private, no-store"})

    @admin.action(description="Завершити всі сеанси вибраних користувачів", permissions=["change"])
    @transaction.atomic
    def revoke_sessions(self, request, queryset):
        for user in queryset:
            end_sessions(user)
            AccessEvent.objects.create(actor=request.user.pk, target=str(user.pk), action="revoke_all", status=200)

    fieldsets = (
        (None, {"fields": ("username", "password")}),
        ("Профіль", {"fields": ("full_name", "role", "is_active", "is_staff", "is_superuser")}),
    )
    add_fieldsets = ((None, {"classes": ("wide",), "fields": (
        "username", "full_name", "role", "password1", "password2",
    )}),)
    list_display = ("username", "full_name", "role", "is_active", "is_superuser")
    list_filter = ("role", "is_active", "is_superuser")
    search_fields = ("username",)

    def get_search_results(self, request, queryset, search_term):
        matches, distinct = super().get_search_results(request, queryset, search_term)
        ids = [pk for pk, name in queryset.values_list("pk", "full_name") if search_term.casefold() in name.casefold()]
        return matches | queryset.filter(pk__in=ids), distinct


@admin.register(ReleaseApproval)
class ReleaseApprovalAdmin(admin.ModelAdmin):
    list_display = ("version", "teacher", "approved_at")
    list_filter = ("version",)
    ordering = ("-approved_at",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.register(CompetitionCategory)
admin.site.register(Competition)
admin.site.register(CompetitionCycle)
admin.site.register(CompetitionStage)


@admin.register(RankingRule)
class RankingRuleAdmin(admin.ModelAdmin):
    list_display = ("code", "title", "published_at", "active")
    fields = ("code", "title", "definition", "published_at")
    actions = ["preview_ranking", "publish_ranking", "activate_ranking"]

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(current=models.Exists(
            ActiveRankingRule.objects.filter(rule_id=models.OuterRef("pk"))))

    @admin.display(boolean=True, description="Активна")
    def active(self, obj):
        return obj.current

    def get_readonly_fields(self, request, obj=None):
        return ("code", "title", "definition", "published_at") if obj and obj.published_at else ("published_at",)

    def get_changeform_initial_data(self, request):
        return {"definition": starter_definition()}

    def has_change_permission(self, request, obj=None):
        return not (obj and obj.published_at) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return bool(obj and not obj.published_at and super().has_delete_permission(request, obj))

    @transaction.atomic
    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        if request.method == "POST" and object_id and object_id.isascii() and object_id.isdecimal() and len(object_id) <= 15:
            # Serialize a draft save with publication before the form decides which fields are writable.
            RankingRule.objects.select_for_update().filter(pk=object_id).first()
        return super().changeform_view(request, object_id, form_url, extra_context)

    def selected_rule(self, request, queryset):
        items = list(queryset[:2])
        if len(items) != 1:
            self.message_user(request, "Оберіть одну версію правил.", messages.ERROR)
            return None
        return items[0]

    @admin.action(description="Перевірити й переглянути правила", permissions=["change"])
    def preview_ranking(self, request, queryset):
        rule = self.selected_rule(request, queryset)
        if rule is None:
            return None
        try:
            definition = rule.snapshot if rule.published_at else compile_definition(rule.definition)
        except ValidationError as error:
            self.message_user(request, " ".join(error.messages), messages.ERROR)
            return None
        return TemplateResponse(request, "admin/ranking_preview.html", self.admin_site.each_context(request) | {
            "title": f"Перегляд правил {rule.code}", "opts": self.model._meta, "rule": rule,
            "outcomes": OUTCOMES.values(), "levels": [
                (name, [points(definition["levels"][key] * definition["factors"][outcome]) for outcome in OUTCOMES])
                for key, name in LEVELS.items()
            ], "mapping": json.dumps(definition, ensure_ascii=False, indent=2),
        })

    @admin.action(description="Опублікувати незмінну версію", permissions=["change"])
    def publish_ranking(self, request, queryset):
        self.apply_rule_action(request, queryset, publish, "Правила опубліковано.")

    @admin.action(description="Активувати опубліковану версію", permissions=["change"])
    def activate_ranking(self, request, queryset):
        self.apply_rule_action(request, queryset, activate, "Змінено активну версію рейтингу.")

    def apply_rule_action(self, request, queryset, action, message):
        rule = self.selected_rule(request, queryset)
        if rule is not None:
            try:
                with transaction.atomic():
                    action(rule.pk)
                    self.log_change(request, rule, message)
            except ValidationError as error:
                self.message_user(request, " ".join(error.messages), messages.ERROR)
            except RankingRule.DoesNotExist:
                self.message_user(request, "Чернетку вже вилучено.", messages.ERROR)
            else:
                self.message_user(request, message, messages.SUCCESS)


@admin.register(Achievement)
class AchievementAdmin(admin.ModelAdmin):
    list_display = ("id", "owner", "status", "declared_team", "team", "updated_at")
    list_filter = ("status", "participation", "competition")
    search_fields = ("competition_proposal",)

    def get_search_results(self, request, queryset, search_term):
        matches, distinct = super().get_search_results(request, queryset, search_term)
        ids = [pk for pk, name in queryset.values_list("pk", "declared_team") if search_term.casefold() in name.casefold()]
        return matches | queryset.filter(pk__in=ids), distinct
    readonly_fields = tuple(field.name for field in Achievement._meta.fields)
    actions = ["link_team", "revise_team_result"]

    def get_queryset(self, request):
        return super().get_queryset(request).exclude(status=Achievement.Status.DRAFT)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.action(description="Підтвердити зв’язок вибраних записів зі спільною командою", permissions=["link_team"])
    def link_team(self, request, queryset):
        with transaction.atomic():
            records = list(Achievement.objects.select_for_update().filter(pk__in=queryset.values("pk")).order_by("pk"))
            team_ids = {record.team_id for record in records if record.team_id}
            if (not records or len(team_ids) > 1 or len({record.owner_id for record in records}) != len(records)
                    or any(record.status != Achievement.Status.SUBMITTED
                           or record.participation != Achievement.Participation.TEAM for record in records)):
                self.message_user(request, "Оберіть по одному поданому командному запису від кожного учасника.", messages.ERROR)
                return
            source = records[0]
            key = duplicate_key(source)
            outcome = source.shared_result()
            if any((record.competition_id, record.cycle_id, record.stage_id) != (source.competition_id, source.cycle_id, source.stage_id)
                   or duplicate_key(record) != key
                   or any(record.shared_result()[field] != outcome[field] for field in ("kind", "award", "placement", "score"))
                   or record.declared_team.casefold() != source.declared_team.casefold() for record in records):
                self.message_user(request, "Команда, конкурс, цикл, етап, секція та спільний результат мають збігатися.", messages.ERROR)
                return
            if team_ids:
                team = TeamParticipation.objects.select_for_update().get(pk=team_ids.pop())
                if team.records.exclude(pk__in=[record.pk for record in records]).filter(
                    owner_id__in=[record.owner_id for record in records],
                ).exists():
                    self.message_user(request, "У цій команді вже є інший запис одного з учасників.", messages.ERROR)
                    return
            else:
                team = TeamParticipation.objects.create(name=source.declared_team, result=outcome)
            for record in records:
                if record.team_id != team.pk:
                    record.team = team
                    record.version += 1
                    update_record(record, ["team", "version"])
                    reset_reviews(record, request.user, all_groups=True)
                    event(request.user, record, "team_linked")
        self.message_user(request, "Зв’язок із командою підтверджено.")

    def has_link_team_permission(self, request):
        return self.has_change_permission(request) and request.user.has_perm("postup.add_teamparticipation")

    @admin.action(description="Оновити командний результат за вибраним записом", permissions=["revise_team"])
    def revise_team_result(self, request, queryset):
        selected = list(queryset.values_list("pk", "team_id")[:2])
        if len(selected) != 1 or not selected[0][1]:
            self.message_user(request, "Виберіть один поданий запис зі встановленим зв’язком із командою.", messages.ERROR)
            return
        source_id, team_id = selected[0]
        with transaction.atomic():
            records = list(Achievement.objects.select_for_update().filter(team_id=team_id).order_by("pk"))
            source = next((record for record in records if record.pk == source_id), None)
            if source is None or source.status != Achievement.Status.SUBMITTED:
                self.message_user(request, "Доступність запису змінилася. Оновіть список.", messages.ERROR)
                return
            team = TeamParticipation.objects.select_for_update().get(pk=team_id)
            result = source.shared_result()
            delta = {f"team_{key}": [team.result.get(key), result[key]]
                     for key in ("kind", "award", "placement", "score") if team.result.get(key) != result[key]}
            if not delta:
                self.message_user(request, "Спільний результат уже збігається з вибраним записом.")
                return
            team.result = result
            team.save(update_fields=["result"])
            for record in records:
                record.version += 1
                update_record(record, ["version"])
                reset_reviews(record, request.user, all_groups=True)
                event(request.user, record, "team_result_changed", details={"changes": delta})
        self.message_user(request, "Спільний результат оновлено. Пов’язані подання повернуто на перевірку.")

    def has_revise_team_permission(self, request):
        return self.has_change_permission(request) and request.user.has_perm("postup.change_teamparticipation")
