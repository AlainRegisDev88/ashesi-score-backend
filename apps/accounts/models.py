from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.db import models
from django.db.models import Q


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create_user(self, email, password, **extra_fields):
        if not email:
            raise ValueError("Email is required.")
        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields["role"] = User.Role.SUPER_ADMIN
        extra_fields["sport"] = None
        return self._create_user(email, password, **extra_fields)


class User(AbstractUser):
    """Staff account. Public viewers never log in (SRD section 3)."""

    class Role(models.TextChoices):
        SUPER_ADMIN = "SUPER_ADMIN", "Super Admin"
        ADMIN = "ADMIN", "Admin"
        REPORTER = "REPORTER", "Reporter"

    username = None
    email = models.EmailField(max_length=254, unique=True)
    first_name = models.CharField(max_length=100, blank=True)
    last_name = models.CharField(max_length=100, blank=True)
    role = models.CharField(max_length=12, choices=Role.choices, default=Role.REPORTER)
    sport = models.ForeignKey(
        "sports.Sport", on_delete=models.PROTECT, null=True, blank=True, related_name="users"
    )

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []

    objects = UserManager()

    class Meta:
        verbose_name = "User"
        verbose_name_plural = "Users"
        indexes = [models.Index(fields=["sport", "role"])]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(role="SUPER_ADMIN", sport__isnull=True)
                    | Q(role__in=["ADMIN", "REPORTER"], sport__isnull=False)
                ),
                name="user_role_sport_scope",
            )
        ]

    def save(self, *args, **kwargs):
        # Only Super Admins may use the Django admin site.
        self.is_staff = self.is_superuser = self.role == self.Role.SUPER_ADMIN
        super().save(*args, **kwargs)

    def __str__(self):
        sport = f" ({self.sport.name})" if self.sport_id else ""
        return f"{self.email} - {self.get_role_display()}{sport}"
