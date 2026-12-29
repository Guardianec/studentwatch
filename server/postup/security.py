"""TOTP enrollment, proof of possession, access records and session control."""
import base64
import secrets
import time
import uuid

import pyotp
from django.conf import settings
from django.contrib.auth import authenticate, logout
from django.contrib.auth.signals import user_logged_in, user_logged_out
from django.contrib.sessions.models import Session
from django.core import signing
from django.db import transaction
from django.dispatch import receiver
from django.http import JsonResponse
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.http import require_http_methods, require_POST

from .api import endpoint, error, json_body, throttled
from .middleware import limit
from .models import AccessEvent, LoginSession, SecondFactor, User
from .vault import seal, unseal


def privileged(user):
    return user.is_staff or user.is_superuser or user.role == User.Role.TEACHER


def required(user):
    return settings.REQUIRE_STAFF_MFA and privileged(user)


def digest(user, value):
    return salted_hmac(f"postup.recovery.{user.pk}", value, algorithm="sha256").hexdigest()


def consume(factor, code):
    if not isinstance(code, str) or not code.isascii() or not 6 <= len(code) <= 40:
        return False
    if len(code) == 6 and code.isascii() and code.isdecimal():
        now = int(time.time()) // 30
        totp = pyotp.TOTP(factor.secret)
        for counter in (now, now - 1, now + 1):
            if counter > factor.last_counter and constant_time_compare(totp.generate_otp(counter), code):
                factor.last_counter = counter
                return True
    elif factor.enabled_at:
        match = digest(factor.user, code.strip().lower())
        for saved in factor.recovery:
            if constant_time_compare(saved, match):
                factor.recovery.remove(saved)
                return True
    return False


def factor_error(request, user, code):
    # Persist the attempt outside the credential transaction, including failed attempts.
    if not SecondFactor.objects.filter(user=user).exists():
        if required(user):
            return "Підключіть другий фактор на сайті Поступу за запрошенням адміністратора."
        return None
    if limit(request, f"otp:{user.pk}", 8, 300, account=True):
        return "Забагато спроб. Зачекайте п’ять хвилин."
    with transaction.atomic():
        factor = SecondFactor.objects.select_for_update().get(user=user)
        if not factor.enabled_at or not consume(factor, code):
            return "Введіть новий код із застосунку або невикористаний резервний код."
        factor.save(update_fields=["last_counter", "recovery"])
        request.verified_factor = factor.enabled_at.isoformat()
    return None


def invite(user):
    # The grant is not the authenticator seed. It expires after 15 minutes.
    return signing.dumps([user.pk, digest(user, user.get_session_auth_hash())], salt="postup.enroll")


def valid_invite(user, grant):
    if not isinstance(grant, str) or not grant.isascii() or len(grant) > 512:
        return False
    try:
        return signing.loads(grant, salt="postup.enroll", max_age=900) == [user.pk, digest(user, user.get_session_auth_hash())]
    except signing.BadSignature:
        return False


def end_sessions(user, keep=None, target=None):
    rows = LoginSession.objects.filter(user=user).exclude(session_key=keep)
    if target:
        rows = rows.filter(pk=target)
    keys = list(rows.values_list("session_key", flat=True))
    Session.objects.filter(pk__in=keys).delete()
    LoginSession.objects.filter(user=user, session_key__in=keys).delete()


@receiver(user_logged_in)
def on_login(sender, request, user, **kwargs):
    if not request.session.session_key:
        request.session.create()
    request.session.pop("pending_factor", None)
    request.session["verified"] = getattr(request, "verified_factor", "")
    request.session["role_at_login"] = [user.role, user.is_staff, user.is_superuser]
    LoginSession.objects.update_or_create(session_key=request.session.session_key, defaults={
        "user": user, "client": "admin" if request.path.startswith("/admin/") else user.role,
    })


@receiver(user_logged_out)
def on_logout(sender, request, user, **kwargs):
    if user is not None:
        LoginSession.objects.filter(user=user, session_key=request.session.session_key).delete()


@require_POST
@endpoint()
def enroll(request):
    blocked = throttled(request, "enroll", 15, 600)
    if blocked:
        return blocked
    data = json_body(request)
    if "confirm" in data:
        pending = request.session.get("pending_factor")
        if not pending or pending["until"] < time.time():
            return error("expired", "Почніть налаштування знову.")
        if limit(request, "confirm:" + str(pending["user"]), 8, 300, account=True):
            return error("throttled", "Зачекайте п’ять хвилин.", 429)
        with transaction.atomic():
            user = User.objects.select_for_update().filter(pk=pending["user"], is_active=True).first()
            if not user or (request.user.is_authenticated and request.user.pk != user.pk) or pending["auth"] != user.get_session_auth_hash():
                return error("expired", "Почніть налаштування знову.")
            if pending["role"] != [user.role, user.is_staff, user.is_superuser]:
                return error("expired", "Роль змінилася. Почніть налаштування знову.", 409)
            current = SecondFactor.objects.select_for_update().filter(user=user).first()
            if (current.enabled_at.isoformat() if current else "") != pending["old"]:
                return error("expired", "Налаштування вже змінились. Почніть знову.", 409)
            secret = unseal(f"enroll:{user.pk}", base64.b64decode(pending["sealed"])).decode()
            factor = SecondFactor(user=user, secret=secret)
            if not consume(factor, data["confirm"]):
                return error("otp", "Перевірте час на телефоні й введіть новий код.")
            codes = [secrets.token_hex(12) for _ in range(8)]
            factor.recovery = [digest(user, code) for code in codes]
            factor.enabled_at = timezone.now()
            factor.save()
            request.audit_actor = user.pk
            request.session.pop("pending_factor")
            if request.user.is_authenticated:
                request.session.cycle_key()
                request.session["verified"] = factor.enabled_at.isoformat()
                LoginSession.objects.create(user=user, session_key=request.session.session_key, client=user.role)
            end_sessions(user, keep=request.session.session_key)
        return JsonResponse({"codes": codes})
    username = request.user.username if request.user.is_authenticated else data.get("username")
    password = data.get("password")
    if not isinstance(username, str) or not isinstance(password, str) or len(password) > 128 or len(username) > 150:
        return error("input", "Вкажіть логін і пароль.")
    if any("\x00" in v or any(0xD800 <= ord(c) <= 0xDFFF for c in v) for v in (username, password)):
        return error("input", "Перевірте логін і пароль.")
    user = authenticate(request, username=username.lower().strip(), password=password)
    if not user:
        return error("credentials", "Перевірте дані входу та запрошення.", 401)
    request.audit_actor = user.pk
    current = SecondFactor.objects.filter(user=user).first()
    if current:
        if not request.user.is_authenticated:
            return error("credentials", "Змініть другий фактор у налаштуваннях безпеки.", 403)
        message = factor_error(request, user, data.get("otp"))
        if message:
            return error("otp", message, 403)
    elif (privileged(user) and not valid_invite(user, data.get("invite"))) or (
            not request.user.is_authenticated and not privileged(user)):
        return error("credentials", "Для першого підключення потрібне чинне запрошення адміністратора.", 403)
    secret = pyotp.random_base32()
    request.session["pending_factor"] = {
        "sealed": base64.b64encode(seal(f"enroll:{user.pk}", secret.encode())).decode(),
        "until": time.time() + 300, "user": user.pk, "auth": user.get_session_auth_hash(),
        "role": [user.role, user.is_staff, user.is_superuser],
        "old": current.enabled_at.isoformat() if current else "",
    }
    return JsonResponse({"secret": secret})


@require_http_methods(["GET", "POST"])
@endpoint()
def account(request):
    if not request.user.is_authenticated:
        return error("session", "Увійдіть знову.", 401)
    key = request.session.session_key
    if request.method == "POST":
        target = json_body(request).get("revoke")
        if target != "others":
            try:
                target = uuid.UUID(str(target))
            except ValueError:
                return error("input", "Оберіть сеанс.")
        with transaction.atomic():
            end_sessions(request.user, key, None if target == "others" else target)
    sessions = LoginSession.objects.filter(user=request.user, session_key__in=Session.objects.filter(
        expire_date__gt=timezone.now()).values("session_key")).order_by("-started_at")
    factor = SecondFactor.objects.filter(user=request.user).first()
    return JsonResponse({"enabled": bool(factor), "privileged": privileged(request.user),
        "remaining": len(factor.recovery) if factor else 0,
        "sessions": [{"id": s.pk, "client": s.client, "start": s.started_at, "current": s.session_key == key}
                     for s in sessions]})


class SignedSessionCookie:
    """A read-only DB dump must not itself contain usable browser credentials."""
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not settings.SIGN_SESSION_COOKIE:
            return self.get_response(request)
        name = settings.SESSION_COOKIE_NAME
        signer = signing.Signer(salt="postup.session.v1", sep=".")
        if name in request.COOKIES:
            try:
                request.COOKIES[name] = signer.unsign(request.COOKIES[name])
            except signing.BadSignature:
                request.COOKIES.pop(name)
        response = self.get_response(request)
        if name in response.cookies and response.cookies[name].value:
            response.cookies[name] = signer.sign(response.cookies[name].value)
        return response


class AccessControl:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not request.path.startswith(("/admin/", "/api/")) or request.path == "/api/health/":
            return self.get_response(request)
        user = request.user
        actor = user.pk
        if user.is_authenticated:
            enabled = SecondFactor.objects.filter(user=user).values_list("enabled_at", flat=True).first()
            if (request.session.get("role_at_login") != [user.role, user.is_staff, user.is_superuser]
                    or (enabled and request.session.get("verified") != enabled.isoformat())
                    or (not enabled and required(user))
                    or not LoginSession.objects.filter(user=user, session_key=request.session.session_key).exists()):
                logout(request)
        response = self.get_response(request)
        match = getattr(request, "resolver_match", None)
        if match and (actor or getattr(request, "audit_actor", None) or (match.url_name == "login" and request.method == "POST")
                      or request.path in ("/api/login/", "/api/security/enroll/")):
            # No query strings, names, IP addresses, document titles, codes or session tokens.
            target = ",".join(str(v) for k, v in match.kwargs.items()
                              if (k.endswith("_id") or k in ("identifier", "pk"))
                              and (isinstance(v, (int, uuid.UUID)) or str(v).isdecimal()))
            AccessEvent.objects.create(actor=getattr(request, "audit_actor", None) or actor or request.user.pk,
                action=(request.method + " " + match.route)[:96], status=response.status_code, target=target[:128])
        response.setdefault("Cache-Control", "no-store")
        return response
