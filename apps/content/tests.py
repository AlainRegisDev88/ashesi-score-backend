from content.models import NewsArticle


def test_publishing_sets_author_and_date(admin_client, super_admin):
    response = admin_client.post(
        "/api/v1/content/news/",
        {"title": "Derby day", "slug": "derby-day", "body": "...", "status": "PUBLISHED"},
    )
    assert response.status_code == 201, response.data
    article = NewsArticle.objects.get(slug="derby-day")
    assert article.author == super_admin
    assert article.published_at is not None


def test_public_sees_only_published(api, super_admin):
    NewsArticle.objects.create(title="Draft", slug="draft", body=".", author=super_admin)
    response = api.get("/api/v1/content/news/")
    assert response.data["count"] == 0


def test_award_needs_matching_target(admin_client, competition, teams):
    url = "/api/v1/content/awards/"
    team = teams[0].pk
    bad = admin_client.post(
        url, {"title": "MVP", "award_type": "MATCH", "competition": competition.pk, "team": team}
    )
    assert bad.status_code == 400
    good = admin_client.post(
        url, {"title": "Champions", "award_type": "COMPETITION", "competition": competition.pk, "team": team}
    )
    assert good.status_code == 201, good.data
