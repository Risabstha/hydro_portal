from django.db import models
from django.contrib.auth.models import AbstractUser, BaseUserManager
from discharge_prediction.models import DischargeStation


class UserManager(BaseUserManager):
    """Define a model manager for User model with no username field."""

    use_in_migrations = True

    def _create_user(self, email, password, **extra_fields):
        """Create and save a User with the given email and password."""
        if not email:
            raise ValueError('The given email must be set')
        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, email, password=None, **extra_fields):
        """Create and save a regular User with the given email and password."""
        extra_fields.setdefault('is_staff', False)
        extra_fields.setdefault('is_superuser', False)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email, password, **extra_fields):
        """Create and save a SuperUser with the given email and password."""
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)

        if extra_fields.get('is_staff') is not True:
            raise ValueError('Superuser must have is_staff=True.')
        if extra_fields.get('is_superuser') is not True:
            raise ValueError('Superuser must have is_superuser=True.')

        return self._create_user(email, password, **extra_fields)


class User(AbstractUser):
    """Custom User model with email as the unique identifier instead of username"""
    
    username = None
    email = models.EmailField('email address', unique=True)
    organization = models.CharField(max_length=255, blank=True)
    phone_number = models.CharField(max_length=20, blank=True)
    is_approved = models.BooleanField(default=False, help_text="Designates whether this user's registration has been approved.")

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = []

    objects = UserManager()

    def __str__(self):
        return self.email


class StationAccess(models.Model):
    """Model to track which users have access to which discharge stations"""
    
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='station_accesses')
    station = models.ForeignKey(DischargeStation, on_delete=models.CASCADE, related_name='user_accesses')
    access_level = models.CharField(max_length=20, choices=[
        ('viewer', 'Viewer'),
        ('editor', 'Editor'),
        ('admin', 'Administrator')
    ], default='viewer')
    granted_at = models.DateTimeField(auto_now_add=True)
    granted_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='granted_accesses')
    
    class Meta:
        unique_together = ['user', 'station']
        verbose_name = "Station Access"
        verbose_name_plural = "Station Accesses"

    def __str__(self):
        return f"{self.user.email} - {self.station.name} ({self.access_level})"
