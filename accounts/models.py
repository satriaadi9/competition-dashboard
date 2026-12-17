from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.db import models
from django.db.models import Q


class UserManager(BaseUserManager):
    def create_user(self, email, **extra):
        user = self.model(email=email.strip().lower(), **extra)
        user.set_unusable_password()
        user.save(using=self._db)
        return user


class User(AbstractBaseUser):
    class Role(models.TextChoices):
        SUPERADMIN = "superadmin", "Superadmin"
        ADMIN = "admin", "Admin"
        VIEWER = "viewer", "Viewer"

    email = models.EmailField(unique=True)
    full_name = models.CharField(max_length=200, blank=True)
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.VIEWER)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []
    objects = UserManager()

    class Meta:
        ordering = ["email"]

    def __str__(self):
        return self.full_name or self.email

    @property
    def is_superadmin(self):
        return self.role == self.Role.SUPERADMIN

    @property
    def manages_incentive(self):
        """Receipts, bank accounts, transfers and the budget, for the prodi they may see. Not the amounts in Settings."""
        return self.role in (self.Role.SUPERADMIN, self.Role.ADMIN)

    def end_sessions(self):
        """Sign this person out everywhere: sessions are tied to the (unusable) password value."""
        self.set_unusable_password()
        self.save(update_fields=["password"])

    def scope_labels(self):
        return [str(s.program or s.faculty) for s in self.scopes.all()]


class Scope(models.Model):
    """What an admin or viewer may see: one prodi or one whole faculty per row."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="scopes")
    program = models.ForeignKey("catalog.Program", on_delete=models.CASCADE, null=True, blank=True)
    faculty = models.ForeignKey("catalog.Faculty", on_delete=models.CASCADE, null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(program__isnull=False, faculty__isnull=True)
                | Q(program__isnull=True, faculty__isnull=False),
                name="scope_is_one_prodi_or_one_faculty",
            )
        ]


class AuditLog(models.Model):
    at = models.DateTimeField(auto_now_add=True)
    actor = models.CharField(max_length=254)
    action = models.CharField(max_length=60)
    target = models.CharField(max_length=300, blank=True)
    detail = models.TextField(blank=True)

    class Meta:
        ordering = ["-at", "-id"]


def audit(user, action, target="", detail=""):
    AuditLog.objects.create(
        actor=user.email if user else "system", action=action, target=str(target)[:300], detail=detail
    )
