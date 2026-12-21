import pytest
from django.db import IntegrityError

from accounts.models import User


@pytest.mark.django_db
def test_superuser_is_super_admin_without_sport(super_admin):
    assert super_admin.role == User.Role.SUPER_ADMIN
    assert super_admin.sport is None


def test_reporter_needs_a_sport(db):
    with pytest.raises(IntegrityError):
        User.objects.create_user(email="r@example.com", password="x", role="REPORTER")


def test_login_with_email_returns_tokens(api, reporter):
    response = api.post(
        "/api/v1/accounts/auth/token/",
        {"email": "reporter@example.com", "password": "pass-12345-word"},
    )
    assert response.status_code == 200, response.data
    assert {"access", "refresh"} <= set(response.data)


def test_me_returns_current_user(api, reporter):
    api.force_authenticate(reporter)
    response = api.get("/api/v1/accounts/users/me/")
    assert response.status_code == 200
    assert response.data["email"] == "reporter@example.com"
    assert response.data["role"] == "REPORTER"


def test_user_list_is_staff_only(api, reporter, super_admin):
    api.force_authenticate(reporter)
    assert api.get("/api/v1/accounts/users/").status_code == 403
    api.force_authenticate(super_admin)
    assert api.get("/api/v1/accounts/users/").status_code == 200


def test_super_admin_creates_reporter(admin_client, football):
    response = admin_client.post(
        "/api/v1/accounts/users/",
        {"email": "new@example.com", "password": "a-strong-pass-99", "role": "REPORTER", "sport": football.pk},
    )
    assert response.status_code == 201, response.data
    assert "password" not in response.data
    assert User.objects.get(email="new@example.com").check_password("a-strong-pass-99")
