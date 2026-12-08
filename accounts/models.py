from django.db import models
from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    class Role(models.TextChoices):
        ADMIN = 'admin', 'Admin'
        TEACHER = 'teacher', 'Teacher'
        STUDENT = 'student', 'Student'

    email = models.EmailField(unique=True)
    role = models.CharField(max_length=10, choices=Role.choices, default=Role.STUDENT)
    is_approved = models.BooleanField(default=False)  # teachers need admin approval

    def save(self, *args, **kwargs):
        if self.is_superuser:          # superusers are always approved admins
            self.role = self.Role.ADMIN
            self.is_approved = True
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.username} ({self.role})'
