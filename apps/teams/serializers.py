
from rest_framework import serializers

from sports.models import Position

from .models import Manager, Player, SquadMembership, Team


class TeamChipSerializer(serializers.ModelSerializer):
    class Meta:
        model = Team
        fields = ["id", "name", "short_name", "slug", "logo"]


class PlayerChipSerializer(serializers.ModelSerializer):
    class Meta:
        model = Player
        fields = ["id", "first_name", "last_name", "slug", "photo"]


class ManagerSerializer(serializers.ModelSerializer):
    team_name = serializers.CharField(source="team.name", read_only=True, allow_null=True)

    class Meta:
        model = Manager
        fields = ["id", "first_name", "last_name", "photo", "team", "team_name", "is_active"]


class TeamSerializer(serializers.ModelSerializer):
    sport_slug = serializers.CharField(source="sport.slug", read_only=True)
    manager = serializers.SerializerMethodField()

    class Meta:
        model = Team
        fields = ["id", "sport", "sport_slug", "name", "short_name", "slug", "logo", "is_active",
                  "manager"]

    def get_manager(self, obj) -> dict | None:
        manager = getattr(obj, "manager", None)
        if manager is None:
            return None
        return {"id": manager.id, "first_name": manager.first_name,
                "last_name": manager.last_name, "photo": manager.photo}

    def validate_sport(self, value):
        if self.instance and self.instance.sport_id != value.id:
            raise serializers.ValidationError("A team's sport can't be changed.")
        return value


class SquadMembershipSerializer(serializers.ModelSerializer):
    team_detail = TeamChipSerializer(source="team", read_only=True)
    player_detail = PlayerChipSerializer(source="player", read_only=True)
    position_code = serializers.CharField(source="position.code", read_only=True)
    position_name = serializers.CharField(source="position.name", read_only=True)

    class Meta:
        model = SquadMembership
        fields = ["id", "player", "player_detail", "team", "team_detail", "sport", "position",
                  "position_code", "position_name", "jersey_number", "start_date", "end_date",
                  "created_by"]
        read_only_fields = ["sport", "created_by"]

    def validate(self, attrs):
        team = attrs.get("team", getattr(self.instance, "team", None))
        position = attrs.get("position", getattr(self.instance, "position", None))
        if team and position and team.sport_id != position.sport_id:
            raise serializers.ValidationError({"position": "Position must belong to the team's sport."})
        start = attrs.get("start_date", getattr(self.instance, "start_date", None))
        end = attrs.get("end_date", getattr(self.instance, "end_date", None))
        if start and end and end <= start:
            raise serializers.ValidationError({"end_date": "Must be after start_date."})
        return attrs


class PlayerSerializer(serializers.ModelSerializer):
    current_teams = serializers.SerializerMethodField()

    class Meta:
        model = Player
        fields = ["id", "first_name", "last_name", "slug", "photo", "is_active", "current_teams"]

    def get_current_teams(self, obj) -> list[dict]:
        rows = [m for m in obj.squad_memberships.all() if m.end_date is None]
        return [{"sport": m.sport_id, "team": TeamChipSerializer(m.team).data,
                 "position": m.position.code, "jersey_number": m.jersey_number,
                 "since": m.start_date} for m in rows]


class TransferSerializer(serializers.Serializer):
    """Sign a player to a team. Closes their open stint in that sport, if any."""

    team = serializers.PrimaryKeyRelatedField(queryset=Team.objects.all())
    position = serializers.PrimaryKeyRelatedField(queryset=Position.objects.all())
    jersey_number = serializers.IntegerField(min_value=0, max_value=99, required=False, allow_null=True)
    start_date = serializers.DateField()

    def validate(self, attrs):
        if attrs["team"].sport_id != attrs["position"].sport_id:
            raise serializers.ValidationError({"position": "Position must belong to the team's sport."})
        if not attrs["team"].is_active:
            raise serializers.ValidationError({"team": "Team is not active."})
        return attrs


class ReleaseSerializer(serializers.Serializer):
    """End a player's current stint in a sport without joining a new team."""

    sport = serializers.IntegerField()
    end_date = serializers.DateField()
