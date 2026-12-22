import io

import pytest
from PIL import Image as PILImage

pytestmark = pytest.mark.django_db


def picture(fmt="PNG", size=(1200, 800)):
    buf = io.BytesIO()
    PILImage.new("RGB", size, (200, 30, 40)).save(buf, format=fmt)
    buf.seek(0)
    buf.name = f"crest.{fmt.lower()}"
    return buf


def test_upload_resizes_and_serves(api, fb_admin, fb_reporter):
    assert api().post("/api/v1/images/", {"file": picture()}, format="multipart").status_code == 401
    assert api(fb_reporter).post("/api/v1/images/", {"file": picture()},
                                 format="multipart").status_code == 403
    r = api(fb_admin).post("/api/v1/images/", {"file": picture()}, format="multipart")
    assert r.status_code == 201, r.data
    assert r.data["width"] == 512 and r.data["height"] == 341
    got = api().get(r.data["url"])
    assert got.status_code == 200 and got["Content-Type"] == "image/webp"
    assert "immutable" in got["Cache-Control"]
    assert PILImage.open(io.BytesIO(got.content)).size == (512, 341)


def test_upload_rejects_non_pictures(api, fb_admin):
    junk = io.BytesIO(b"<svg onload=alert(1)>")
    junk.name = "x.svg"
    r = api(fb_admin).post("/api/v1/images/", {"file": junk}, format="multipart")
    assert r.status_code == 400 and "file" in r.data


def test_competition_has_logo(api, superadmin, league):
    r = api(superadmin).patch(f"/api/v1/competitions/{league.id}/", {"logo": "/api/v1/images/x/"})
    assert r.status_code == 200 and r.data["logo"] == "/api/v1/images/x/"
