from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers

User = get_user_model()


class UserSerializer(serializers.ModelSerializer):
    password = serializers.CharField(
        write_only=True, required=False, validators=[validate_password], style={"input_type": "password"}
    )
    sport_name = serializers.CharField(source="sport.name", read_only=True, default=None)

    class Meta:
        model = User
        fields = [
            "id", "email", "first_name", "last_name", "role", "sport", "sport_name",
            "is_active", "last_login", "password",
        ]
        read_only_fields = ["id", "last_login"]

    def validate(self, attrs):
        role = attrs.get("role", getattr(self.instance, "role", User.Role.REPORTER))
        sport = attrs.get("sport", getattr(self.instance, "sport", None))
        if role == User.Role.SUPER_ADMIN and sport is not None:
            raise serializers.ValidationError({"sport": "A Super Admin covers every sport; leave this empty."})
        if role in (User.Role.ADMIN, User.Role.REPORTER) and sport is None:
            raise serializers.ValidationError({"sport": "Admins and Reporters must be assigned a sport."})
        if self.instance is None and not attrs.get("password"):
            raise serializers.ValidationError({"password": "A password is required for a new user."})
        return attrs

    def create(self, validated_data):
        password = validated_data.pop("password")
        if validated_data.get("role") == User.Role.SUPER_ADMIN:
            validated_data["is_staff"] = True
        return User.objects.create_user(password=password, **validated_data)

    def update(self, instance, validated_data):
        password = validated_data.pop("password", None)
        instance = super().update(instance, validated_data)
        if password:
            instance.set_password(password)
            instance.save(update_fields=["password"])
        return instance
