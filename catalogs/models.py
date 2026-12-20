from django.db import models


class Direction(models.Model):
    """Направление классифицирует как работы, так и документы."""

    code = models.CharField("Код", max_length=64, unique=True)
    name = models.CharField("Направление", max_length=255)
    is_active = models.BooleanField("Активно", default=True)

    class Meta:
        verbose_name = "направление"
        verbose_name_plural = "Направления"

    def __str__(self):
        return self.name


class Organization(models.Model):
    """Справочник организаций, допускающий несколько значений в одном объекте."""

    name = models.CharField("Организация", max_length=255)
    is_active = models.BooleanField("Активна", default=True)

    external_id = models.CharField(
        "Идентификатор 1С", max_length=255, unique=True, null=True, blank=True
    )

    class Meta:
        verbose_name = "организация"
        verbose_name_plural = "Организации"

    def __str__(self):
        return self.name


class Site(models.Model):
    """Справочник участков, общий для работ и архива."""

    name = models.CharField("Участок", max_length=255)
    is_active = models.BooleanField("Активен", default=True)

    class Meta:
        verbose_name = "участок"
        verbose_name_plural = "Участки"

    def __str__(self):
        return self.name
