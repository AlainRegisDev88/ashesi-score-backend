def test_sport_list_and_detail_are_public(api, football):
    response = api.get("/api/v1/sports/sports/")
    assert response.status_code == 200
    assert response.data["results"][0]["period_length_seconds"] == 2700
    assert api.get("/api/v1/sports/sports/football/").status_code == 200


def test_filtering_works(api, football, event_types):
    response = api.get("/api/v1/sports/event-types/", {"is_shootout": "true"})
    assert [e["code"] for e in response.data["results"]] == ["SHOOTOUT_SCORED"]
