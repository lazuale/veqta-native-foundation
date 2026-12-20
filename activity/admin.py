from django.contrib import admin

from catalogs.admin import CodedCatalogAdmin

from .models import OperationKind

admin.site.register(OperationKind, CodedCatalogAdmin)
