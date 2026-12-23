from django.contrib.auth.models import AbstractBaseUser, PermissionsMixin, BaseUserManager
from django.db import models


class UserManager(BaseUserManager):
    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError("L'email est obligatoire")
        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('role', User.ADMIN)
        return self.create_user(email, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    ADMIN = 'admin'
    MODERATEUR = 'moderateur'
    RESPONSABLE_COMMERCIAL = 'responsable_commercial'
    COMMERCIAL = 'commercial'
    RESPONSABLE_OPERATIONS = 'responsable_operations'
    CHARGE_OPERATIONS = 'charge_operations'
    OPERATIONNEL = 'operationnel'
    RESPONSABLE_FACTURATION = 'responsable_facturation'
    RUNNER = 'runner'
    RESPONSABLE_LINGE = 'responsable_linge'
    CLIENT_CONCIERGERIE = 'client_conciergerie'

    ROLE_CHOICES = [
        (ADMIN, 'Administrateur'),
        (MODERATEUR, 'Modérateur'),
        (RESPONSABLE_COMMERCIAL, 'Responsable Commercial'),
        (COMMERCIAL, 'Commercial'),
        (RESPONSABLE_OPERATIONS, 'Responsable des Opérations'),
        (CHARGE_OPERATIONS, 'Chargée des Opérations'),
        (OPERATIONNEL, 'Opérationnel'),
        (RESPONSABLE_FACTURATION, 'Responsable Facturation'),
        (RUNNER, 'Runner / Chauffeur Livreur'),
        (RESPONSABLE_LINGE, 'Responsable Linge / Blanchisserie'),
        (CLIENT_CONCIERGERIE, 'Client Conciergerie'),
    ]

    email = models.EmailField(unique=True)
    username = models.CharField(max_length=150, unique=True, null=True, blank=True)
    first_name = models.CharField(max_length=100, blank=True, default='')
    last_name = models.CharField(max_length=100, blank=True, default='')
    role = models.CharField(max_length=30, choices=ROLE_CHOICES, default=COMMERCIAL)
    client = models.ForeignKey(
        'clients.Client',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='portail_users',
        verbose_name="Client Conciergerie lié"
    )
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    is_hidden_technical = models.BooleanField(
        default=False,
        verbose_name="Compte technique masqué (invisible dans les filtres/listes CRM)",
    )
    phone = models.CharField(max_length=50, blank=True, default='')
    city = models.CharField(max_length=100, blank=True, default='Casablanca')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = UserManager()

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = ['first_name', 'last_name']

    class Meta:
        verbose_name = 'Utilisateur'
        verbose_name_plural = 'Utilisateurs'
        ordering = ['first_name', 'last_name']

    @property
    def is_technical_hidden(self) -> bool:
        if self.is_hidden_technical:
            return True
        from django.conf import settings
        hidden_emails = getattr(settings, 'HIDDEN_TECHNICAL_USER_EMAILS', []) or []
        return bool(self.email and self.email.strip().lower() in hidden_emails)

    def __str__(self):
        if self.is_technical_hidden:
            return "Support Technique"
        return f"{self.first_name} {self.last_name} ({self.email})"

    @property
    def full_name(self):
        if self.is_technical_hidden:
            return "Support Technique"
        return f"{self.first_name} {self.last_name}".strip()

    def save(self, *args, **kwargs):
        if not self.username:
            # Generate unique username from email
            base_username = self.email.split('@')[0] if self.email else "user"
            import re
            base_username = re.sub(r'[^a-zA-Z0-9_]', '', base_username)
            if not base_username:
                base_username = "user"
            username = base_username
            counter = 1
            qs = self.__class__.objects.all()
            if self.pk:
                qs = qs.exclude(pk=self.pk)
            while qs.filter(username__iexact=username).exists():
                username = f"{base_username}{counter}"
                counter += 1
            self.username = username
        super().save(*args, **kwargs)


class RolePermission(models.Model):
    role = models.CharField(max_length=100, unique=True)
    permissions = models.JSONField(default=list)

    class Meta:
        verbose_name = "Permission de Rôle"
        verbose_name_plural = "Permissions de Rôle"

    def __str__(self):
        return f"{self.role}"


class PasswordResetCode(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='reset_codes')
    code = models.CharField(max_length=6)
    created_at = models.DateTimeField(auto_now_add=True)
    is_used = models.BooleanField(default=False)
    attempts = models.PositiveSmallIntegerField(default=0)

    class Meta:
        verbose_name = "Code de réinitialisation"
        verbose_name_plural = "Codes de réinitialisation"
        ordering = ['-created_at']

    def is_valid(self):
        from django.utils import timezone
        from datetime import timedelta
        # Code valid for 15 minutes and max 5 failed attempts
        return (
            not self.is_used
            and self.attempts < 5
            and timezone.now() < self.created_at + timedelta(minutes=15)
        )

    def __str__(self):
        return f"Reset code for {self.user.email} (valid: {self.is_valid()})"
