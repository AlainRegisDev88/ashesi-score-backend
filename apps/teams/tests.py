from teams.models import SquadMembership


def test_squad_membership_sets_created_by_and_sport(admin_client, players, teams, super_admin):
    player = players[teams[0].pk][0]
    current = SquadMembership.objects.get(player=player)
    admin_client.patch(f"/api/v1/teams/squads/{current.pk}/", {"end_date": "2026-06-01"})
    response = admin_client.post(
        "/api/v1/teams/squads/",
        {"player": player.pk, "team": teams[1].pk, "position": current.position_id, "start_date": "2026-06-01"},
    )
    assert response.status_code == 201, response.data
    membership = SquadMembership.objects.get(pk=response.data["id"])
    assert membership.created_by == super_admin
    assert membership.sport == teams[1].sport


def test_overlapping_stint_is_rejected(admin_client, players, teams):
    player = players[teams[0].pk][0]
    current = SquadMembership.objects.get(player=player)
    response = admin_client.post(
        "/api/v1/teams/squads/",
        {"player": player.pk, "team": teams[1].pk, "position": current.position_id, "start_date": "2026-03-01"},
    )
    assert response.status_code == 400


def test_player_shows_current_squad_with_name(api, players, teams):
    player = players[teams[0].pk][0]
    response = api.get(f"/api/v1/teams/players/{player.slug}/")
    assert response.status_code == 200
    assert response.data["current_squads"][0]["team_name"] == teams[0].name
