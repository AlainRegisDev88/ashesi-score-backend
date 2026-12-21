from rest_framework import serializers

from core.serializers import current_value

from .models import Manager, Player, SquadMembership, Team


class TeamSerializer(serializers.ModelSerializer):
    class Meta:
        model = Team
        fields = ["id", "sport", "name", "short_name", "slug", "logo", "is_active"]


class ManagerSerializer(serializers.ModelSerializer):
    team_name = serializers.CharField(source="team.name", read_only=True, default=None)

    class Meta:
        model = Manager
        fields = ["id", "team", "team_name", "first_name", "last_name", "photo", "is_active"]


class SquadMembershipSerializer(serializers.ModelSerializer):
    player_name = serializers.CharField(source="player.full_name", read_only=True)
    team_name = serializers.CharField(source="team.name", read_only=True)
    position_name = serializers.CharField(source="position.name", read_only=True)

    class Meta:
        model = SquadMembership
        fields = [
            "id", "player", "player_name", "team", "team_name", "sport", "position",
            "position_name", "jersey_number", "start_date", "end_date", "created_by",
        ]
        # sport is copied from the team; created_by is the requesting user.
        read_only_fields = ["sport", "created_by"]

    def validate(self, attrs):
        team = current_value(self, attrs, "team")
        position = current_value(self, attrs, "position")
        if team is not None and position is not None and position.sport_id != team.sport_id:
            raise serializers.ValidationError({"position": "Position must belong to the team's sport."})
        if team is not None:
            attrs["sport"] = team.sport
        return attrs


class PlayerSerializer(serializers.ModelSerializer):
    current_squads = serializers.SerializerMethodField()

    class Meta:
        model = Player
        fields = ["id", "first_name", "last_name", "slug", "photo", "is_active", "current_squads"]

    def get_current_squads(self, obj):
        # Uses the prefetched squad_memberships when the view provides them.
        current = [m for m in obj.squad_memberships.all() if m.end_date is None]
        return SquadMembershipSerializer(current, many=True).data
