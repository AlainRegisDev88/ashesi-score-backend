import pytest
from django.db import IntegrityError

from accounts.models import User
from conftest import PASSWORD, make_user
from core.models import AuditLog

pytestmark = pytest.mark.django_db


def test_login_with_email_returns_tokens_and_user(api, fb_reporter):
    r = api().post("/api/v1/auth/login/", {"email": fb_reporter.email, "password": PASSWORD})
    assert r.status_code == 200, r.data
    assert r.data["access"] and r.data["refresh"]
    assert r.data["user"]["role"] == "REPORTER"
    assert r.data["user"]["sport_slug"] == "football"

    token = r.data["access"]
    client = api()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    assert client.get("/api/v1/auth/me/").data["email"] == fb_reporter.email


def test_wrong_password_rejected(api, fb_reporter):
    r = api().post("/api/v1/auth/login/", {"email": fb_reporter.email, "password": "nope"})
    assert r.status_code == 401


def test_role_sport_rule_enforced_in_database(football):
    with pytest.raises(IntegrityError):
        User.objects.create_user(email="x@a.test", password="x", role="ADMIN", sport=None)


def test_super_admin_gets_django_admin_access(superadmin, fb_admin):
    assert superadmin.is_staff and superadmin.is_superuser
    assert not fb_admin.is_staff


def test_only_super_admin_manages_users(api, superadmin, fb_admin, football):
    payload = {"email": "new@ashesi.test", "password": PASSWORD, "role": "REPORTER",
               "sport": football.id}
    assert api(fb_admin).post("/api/v1/users/", payload).status_code == 403
    r = api(superadmin).post("/api/v1/users/", payload)
    assert r.status_code == 201, r.data
    assert "password" not in r.data
    log = AuditLog.objects.get(entity_type="User", entity_id=r.data["id"])
    assert "password" not in log.changes["after"]


def test_reporter_needs_sport(api, superadmin):
    r = api(superadmin).post("/api/v1/users/", {"email": "n@a.test", "password": PASSWORD,
                                                  "role": "REPORTER"})
    assert r.status_code == 400 and "sport" in r.data


def test_change_password(api, fb_reporter):
    r = api(fb_reporter).post("/api/v1/auth/change-password/",
                              {"current_password": PASSWORD, "new_password": "An0ther-good-pass"})
    assert r.status_code == 200 and r.data["access"] and r.data["refresh"]
    fb_reporter.refresh_from_db()
    assert fb_reporter.check_password("An0ther-good-pass")


def test_inactive_user_cannot_login(api, football):
    u = make_user("gone@ashesi.test", "REPORTER", football)
    u.is_active = False
    u.save()
    assert api().post("/api/v1/auth/login/", {"email": u.email, "password": PASSWORD}).status_code == 401


def login(api, email, password=PASSWORD, **headers):
    return api().post("/api/v1/auth/login/", {"email": email, "password": password}, **headers)


def test_login_limit_cannot_be_dodged_with_a_fake_ip(api, fb_reporter, fb_admin):
    codes = [login(api, fb_reporter.email.upper() if i % 2 else fb_reporter.email, "guess",
                   HTTP_X_FORWARDED_FOR=f"10.0.0.{i}").status_code for i in range(11)]
    assert codes == [401] * 10 + [429]
    # Other accounts aren't affected.
    assert login(api, fb_admin.email, HTTP_X_FORWARDED_FOR="10.0.1.1").status_code == 200


def test_changing_the_password_signs_out_other_devices(api, fb_reporter):
    phone, laptop = login(api, fb_reporter.email).data, login(api, fb_reporter.email).data
    client = api()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {laptop['access']}")
    new = client.post("/api/v1/auth/change-password/",
                      {"current_password": PASSWORD, "new_password": "An0ther-good-pass"}).data

    def works(tokens):
        c = api()
        c.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
        return (c.get("/api/v1/auth/me/").status_code,
                api().post("/api/v1/auth/refresh/", {"refresh": tokens["refresh"]}).status_code)

    assert works(phone) == (401, 401)
    assert works(new) == (200, 200)


def test_last_super_admin_cannot_be_removed(api, superadmin, football):
    url = f"/api/v1/users/{superadmin.id}/"
    c = api(superadmin)
    assert c.patch(url, {"is_active": False}).status_code == 400
    assert c.patch(url, {"role": "ADMIN", "sport": football.id}).status_code == 400
    assert c.patch(url, {"first_name": "Ama"}).status_code == 200
    make_user("second@ashesi.test", "SUPER_ADMIN")
    assert c.patch(url, {"is_active": False}).status_code == 200
