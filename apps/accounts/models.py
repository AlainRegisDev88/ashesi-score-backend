from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.db import models


class UserManager(BaseUserManager):
    """Users log in with their email address; there is no username."""

    use_in_migrations = True

    def _create_user(self, email, password, **extra_fields):
        if not email:
            raise ValueError("An email address is required.")
        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("role", User.Role.SUPER_ADMIN)
        extra_fields["sport"] = None
        if extra_fields.get("is_staff") is not True or extra_fields.get("is_superuser") is not True:
            raise ValueError("A superuser must have is_staff=True and is_superuser=True.")
        return self._create_user(email, password, **extra_fields)


class User(AbstractUser):
    """
    Staff account (Data Model v2 section 4.1). The public does not log in, so
    there is no viewer role. Admins and Reporters are scoped to one sport;
    Super Admins cover every sport.
    """

    class Role(models.TextChoices):
        SUPER_ADMIN = "SUPER_ADMIN", "Super Admin"
        ADMIN = "ADMIN", "Admin"
        REPORTER = "REPORTER", "Reporter"

    username = None
    email = models.EmailField("email address", max_length=254, unique=True)
    first_name = models.CharField(max_length=100, blank=True)
    last_name = models.CharField(max_length=100, blank=True)
    role = models.CharField(max_length=12, choices=Role.choices, default=Role.REPORTER)
    sport = models.ForeignKey(
        "sports.Sport",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="users",
    )

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []

    objects = UserManager()

    class Meta:
        verbose_name = "User"
        verbose_name_plural = "Users"
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(role="SUPER_ADMIN", sport__isnull=True)
                    | models.Q(role__in=["ADMIN", "REPORTER"], sport__isnull=False)
                ),
                name="user_role_sport_scope",
            )
        ]
        indexes = [models.Index(fields=["sport", "role"], name="user_sport_role_idx")]

    def __str__(self):
        sport_info = f" ({self.sport.name})" if self.sport_id else ""
        return f"{self.email} - {self.get_role_display()}{sport_info}"

    @property
    def is_super_admin(self):
        return self.role == self.Role.SUPER_ADMIN
