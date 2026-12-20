from django.contrib.auth.models import AbstractUser


class User(AbstractUser):
    """Штатный AbstractUser; собственные поля и механизм авторизации не добавляются."""
    pass
