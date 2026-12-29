import base64
import os
import time
import uuid
from unittest.mock import patch

import pyotp
from django.conf import settings
from django.contrib.sessions.models import Session
from django.db import connection
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.db import close_old_connections
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import skipUnless

from .models import AccessEvent, AcademicProfile, AttachmentContent, LoginSession, SecondFactor, User
from .security import invite
from .tests import PASSWORD, post, teacher
from .vault import VaultError, seal, unseal


@override_settings(REQUIRE_STAFF_MFA=True, SIGN_SESSION_COOKIE=True,
                   PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class SecurityTests(TestCase):
    def setUp(self):
        self.person = teacher("mentor")
        self.creds = {"username": "mentor", "password": PASSWORD, "client": "teacher"}
        self.path = "/api/security/enroll/"

    def provision(self, user=None):
        user = user or self.person
        pending = post(self.client, self.path, {"username": user.username, "password": PASSWORD, "invite": invite(user)})
        self.assertEqual(pending.status_code, 200, pending.content)
        seed = pending.json()["secret"]
        self.assertIsNone(self.client.get("/api/session/").json()["user"])
        session = Session.objects.last()
        self.assertNotIn(seed, str(session.get_decoded()))
        code = pyotp.TOTP(seed).now()
        result = post(self.client, self.path, {"confirm": code})
        self.assertEqual(result.status_code, 200, result.content)
        codes = result.json()["codes"]
        self.assertEqual(len(set(codes)), 8)
        self.assertNotIn(codes[0], str(SecondFactor.objects.get(user=user).recovery))
        self.assertEqual(post(self.client, self.path, {"confirm": code}).status_code, 400)
        return seed, codes

    def test_privileged_setup_no_bypass_and_recovery_single_use(self):
        self.assertEqual(post(self.client, "/api/login/", self.creds).status_code, 403)
        self.assertEqual(post(self.client, self.path, self.creds).status_code, 403)
        self.assertEqual(post(self.client, self.path, self.creds | {"invite": invite(teacher("other"))}).status_code, 403)
        seed, codes = self.provision()
        def login(code):
            return post(Client(), "/api/login/", self.creds | {"otp": code}).status_code
        self.assertEqual(login(pyotp.TOTP(seed).generate_otp(SecondFactor.objects.get().last_counter)), 403)
        self.assertEqual(login(codes[0]), 200)
        self.assertEqual(login(codes[0]), 403)
        next_code = pyotp.TOTP(seed).generate_otp(SecondFactor.objects.get().last_counter + 1)
        self.assertEqual(login(next_code), 200)
        self.assertEqual(login(next_code), 403)
        self.assertEqual(post(self.client, self.path, self.creds | {"invite": invite(self.person)}).status_code, 403)

    def test_admin_requires_factor_and_session_revocation(self):
        admin = User.objects.create_superuser(username="staff", password=PASSWORD)
        data = {"username": "staff", "password": PASSWORD}
        self.assertContains(self.client.get("/admin/login/"), 'name="otp"')
        self.assertEqual(self.client.post("/admin/login/", data).status_code, 200)
        self.assertEqual(self.client.get("/admin/").status_code, 302)
        _, codes = self.provision(admin)
        self.assertEqual(self.client.post("/admin/login/", data | {"otp": codes[0]}).status_code, 302)
        self.assertEqual(self.client.get("/admin/").status_code, 200)
        self.assertEqual(self.client.get("/admin/postup/accessevent/").status_code, 200)
        self.assertEqual(self.client.get("/admin/postup/accessevent/add/").status_code, 403)
        result = self.client.post("/admin/postup/user/", {"action": "issue_invitation",
                                  "_selected_action": [self.person.pk], "index": 0})
        self.assertContains(result, "Запрошення")
        self.assertIn("no-store", result.headers["Cache-Control"])
        self.assertTrue(AccessEvent.objects.filter(action="operator_invite", target=str(self.person.pk)).exists())

    def test_session_cookie_requires_signature_and_does_not_leak_to_ui(self):
        _, codes = self.provision()
        clients = [Client(), Client()]
        for i, client in enumerate(clients):
            result = post(client, "/api/login/", self.creds | {"otp": codes[i]})
            self.assertEqual(result.status_code, 200)
            self.assertTrue(result.cookies[settings.SESSION_COOKIE_NAME]["httponly"])
        current, second = clients
        key = LoginSession.objects.first().session_key
        outsider = Client()
        outsider.cookies[settings.SESSION_COOKIE_NAME] = key
        self.assertIsNone(outsider.get("/api/session/").json()["user"])
        response = current.get("/api/security/")
        self.assertNotIn(key.encode(), response.content)
        sessions = response.json()["sessions"]
        self.assertEqual(len(sessions), 2)
        other = next(s for s in sessions if not s["current"])
        self.assertEqual(len(post(current, "/api/security/", {"revoke": other["id"]}).json()["sessions"]), 1)
        self.assertEqual(second.get("/api/groups/").status_code, 401)
        self.assertEqual(current.get("/api/groups/").status_code, 200)
        self.person.is_staff = True
        self.person.save()
        self.assertEqual(current.get("/api/groups/").status_code, 401)

    def test_student_reauth_rotation_and_scoped_revoke(self):
        alice = User.objects.create_user(username="alice", password=PASSWORD)
        bob = User.objects.create_user(username="bob", password=PASSWORD)
        a, b, old = Client(), Client(), Client()
        for client, user in ((a, alice), (b, bob), (old, alice)):
            self.assertEqual(post(client, "/api/login/", self.creds | {"username": user.username, "client": "student"}).status_code, 200)
        post(a, "/api/security/", {"revoke": b.get("/api/security/").json()["sessions"][0]["id"]})
        self.assertEqual(b.get("/api/profile/").status_code, 200)
        self.assertEqual(post(a, self.path, {"password": "wrong"}).status_code, 401)
        secret = post(a, self.path, {"password": PASSWORD}).json()["secret"]
        codes = post(a, self.path, {"confirm": pyotp.TOTP(secret).now()}).json()["codes"]
        self.assertEqual(old.get("/api/profile/").status_code, 401)
        self.assertEqual(a.get("/api/profile/").status_code, 200)
        self.assertEqual(post(a, self.path, {"password": PASSWORD}).status_code, 403)
        new = post(a, self.path, {"password": PASSWORD, "otp": codes[0]}).json()["secret"]
        self.assertNotEqual(secret, new)
        self.assertEqual(post(a, self.path, {"confirm": pyotp.TOTP(new).now()}).status_code, 200)
        self.assertEqual(post(old, "/api/login/", self.creds | {"username":"alice", "client":"student", "otp": codes[1]}).status_code, 403)

    def test_expiry_and_rate_limit_independent_of_client_address(self):
        grant = invite(self.person)
        with patch("time.time", return_value=time.time() + 1000):
            self.assertEqual(post(self.client, self.path, self.creds | {"invite": grant}).status_code, 403)
        _, codes = self.provision()
        for i in range(8):
            post(self.client, "/api/login/", self.creds | {"otp": "invalid"}, REMOTE_ADDR=f"192.0.2.{i}")
        self.assertEqual(post(self.client, "/api/login/", self.creds | {"otp": codes[0]}).status_code, 403)

    def test_audit_privacy_and_csrf(self):
        client = Client(enforce_csrf_checks=True)
        for url in (self.path, "/api/security/"):
            self.assertEqual(post(client, url, self.creds).status_code, 403)
        _, codes = self.provision()
        post(self.client, "/api/login/", self.creds | {"otp": codes[0]})
        self.assertEqual(self.client.get("/api/students/125/profile/?search=PRIVATE").status_code, 404)
        event = AccessEvent.objects.filter(target="125").last()
        self.assertEqual((event.actor, event.status), (self.person.pk, 404))
        rows = str(list(AccessEvent.objects.values()))
        for value in ("PRIVATE", PASSWORD, self.person.full_name, codes[0], LoginSession.objects.get().session_key):
            self.assertNotIn(value, rows)

    def test_profile_disclosure_requires_explicit_consent(self):
        from .models import StudyGroup, Membership
        from .tests import patch as update
        pupil = User.objects.create_user(username="minor", password=PASSWORD)
        group = StudyGroup.objects.create(owner=self.person, name="QA", year=2026)
        Membership.objects.create(group=group, student=pupil, status="approved")
        profile = AcademicProfile.objects.create(student=pupil, locality="Місто", links=["https://example.org"])
        _, codes = self.provision()
        post(self.client, "/api/login/", self.creds | {"otp": codes[0]})
        path = f"/api/students/{pupil.pk}/profile/"
        self.assertEqual(self.client.get(path).json()["locality"], "")
        owner = Client()
        post(owner, "/api/login/", self.creds | {"username":"minor", "client":"student"})
        for revision, share in enumerate((True, False)):
            response = update(owner, "/api/profile/", {"revision": revision, "share_location_links": share})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(self.client.get(path).json()["links"], profile.links if share else [])
            self.assertEqual(owner.get("/api/profile/").json()["links"], profile.links)

    def test_ciphertext_authentication_and_missing_keys(self):
        profile = AcademicProfile.objects.create(student=self.person, locality="Нове місто", links=["private"])
        with connection.cursor() as cursor:
            cursor.execute("SELECT locality, links FROM postup_academicprofile WHERE id=%s", [profile.pk])
            raw = str(cursor.fetchone())
            self.assertNotIn("private", raw)
            self.assertNotIn(profile.locality, raw)
        blob = seal("a", b"test")
        self.assertNotEqual(blob, seal("a", b"test"))
        for context, value in (("b", blob), ("a", blob[:-1]), ("a", b"plain")):
            with self.assertRaises(VaultError):
                unseal(context, value)
        doc = AttachmentContent(attachment_id=uuid.uuid4(), data=b"pdf")
        doc.attachment_id = uuid.uuid4()
        with self.assertRaises(VaultError):
            _ = doc.data
        with override_settings(FIELD_KEYS="wrong:" + base64.b64encode(os.urandom(32)).decode()):
            with self.assertRaises(VaultError):
                profile.refresh_from_db()

@skipUnless(connection.vendor == "postgresql", "Requires PostgreSQL row locks")
@override_settings(REQUIRE_STAFF_MFA=True)
class ConcurrentFactorTests(TransactionTestCase):
    def test_otp_can_establish_exactly_one_session(self):
        user = teacher("race")
        from django.utils import timezone
        factor = SecondFactor.objects.create(user=user, secret=pyotp.random_base32(), enabled_at=timezone.now())
        code = pyotp.TOTP(factor.secret).now()
        barrier = Barrier(2, timeout=8)

        def login(ip):
            try:
                barrier.wait()
                return post(Client(), "/api/login/", {"username": user.username, "password": PASSWORD,
                    "client": "teacher", "otp": code}, REMOTE_ADDR=ip).status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(login, ["192.0.2.1", "192.0.2.2"]))
        self.assertEqual(sorted(results), [200, 403])
        self.assertEqual(LoginSession.objects.filter(user=user).count(), 1)
