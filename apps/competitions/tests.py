from competitions.models import Competition


def test_new_competition_copies_rules_and_ranking_template(admin_client, football):
    response = admin_client.post(
        "/api/v1/competitions/competitions/",
        {"sport": football.pk, "name": "Ashesi Cup", "competition_type": "CUP",
         "start_date": "2026-09-01", "end_date": "2026-12-01"},
    )
    assert response.status_code == 201, response.data
    competition = Competition.objects.get(pk=response.data["id"])
    assert competition.extra_time_period_length_seconds == 900
    assert competition.shootout_enabled is True
    assert list(competition.ranking_rules.values_list("criterion", flat=True)) == [
        "POINTS", "SCORE_DIFFERENCE", "SCORE_FOR",
    ]


def test_end_date_before_start_is_rejected(admin_client, football):
    response = admin_client.post(
        "/api/v1/competitions/competitions/",
        {"sport": football.pk, "name": "Bad", "start_date": "2026-09-01", "end_date": "2026-08-01"},
    )
    assert response.status_code == 400
