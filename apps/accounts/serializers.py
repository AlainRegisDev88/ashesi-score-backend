from django.contrib.auth import password_validation
from rest_framework import serializers
from rest_framework_simplejwt.exceptions import AuthenticationFailed
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer, TokenRefreshSerializer
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.utils import get_md5_hash_password

from .models import User


class UserSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, required=False, min_length=8)
    sport_slug = serializers.CharField(source="sport.slug", read_only=True, allow_null=True)

    class Meta:
        model = User
        fields = ["id", "email", "first_name", "last_name", "role", "sport", "sport_slug",
                  "is_active", "last_login", "password"]
        read_only_fields = ["id", "last_login"]

    def validate(self, attrs):
        role = attrs.get("role", getattr(self.instance, "role", None))
        sport = attrs.get("sport", getattr(self.instance, "sport", None))
        if role == User.Role.SUPER_ADMIN and sport is not None:
            raise serializers.ValidationError({"sport": "A Super Admin is not tied to a sport."})
        if role in (User.Role.ADMIN, User.Role.REPORTER) and sport is None:
            raise serializers.ValidationError({"sport": "Admins and Reporters need a sport."})
        if self.instance is None and not attrs.get("password"):
            raise serializers.ValidationError({"password": "A password is required."})
        if attrs.get("password"):
            password_validation.validate_password(attrs["password"])
        return attrs

    def create(self, validated_data):
        password = validated_data.pop("password")
        return User.objects.create_user(password=password, **validated_data)

    def update(self, instance, validated_data):
        password = validated_data.pop("password", None)
        for key, value in validated_data.items():
            setattr(instance, key, value)
        if password:
            instance.set_password(password)
        instance.save()
        return instance


class MeSerializer(serializers.ModelSerializer):
    sport_slug = serializers.CharField(source="sport.slug", read_only=True, allow_null=True)

    class Meta:
        model = User
        fields = ["id", "email", "first_name", "last_name", "role", "sport", "sport_slug"]
        read_only_fields = fields


class LoginSerializer(TokenObtainPairSerializer):
    """POST {email, password} -> {access, refresh, user}."""

    def validate(self, attrs):
        data = super().validate(attrs)
        data["user"] = MeSerializer(self.user).data
        return data


class RefreshSerializer(TokenRefreshSerializer):
    """Refuses a refresh token issued before the password changed, or for a deleted account."""

    def validate(self, attrs):
        token = self.token_class(attrs["refresh"])
        user = User.objects.filter(pk=token.payload.get(api_settings.USER_ID_CLAIM)).first()
        if user is None or (token.payload.get(api_settings.REVOKE_TOKEN_CLAIM)
                            != get_md5_hash_password(user.password)):
            raise AuthenticationFailed("Sign in again.", "password_changed")
        return super().validate(attrs)


class TokenPairSerializer(serializers.Serializer):
    access = serializers.CharField()
    refresh = serializers.CharField()


class ChangePasswordSerializer(serializers.Serializer):
    current_password = serializers.CharField()
    new_password = serializers.CharField(min_length=8)

    def validate_current_password(self, value):
        if not self.context["request"].user.check_password(value):
            raise serializers.ValidationError("Current password is incorrect.")
        return value

    def validate_new_password(self, value):
        password_validation.validate_password(value, self.context["request"].user)
        return value
