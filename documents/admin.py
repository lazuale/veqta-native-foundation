from django.contrib import admin

from catalogs.admin import CodedCatalogAdmin

from .models import DocumentKind

admin.site.register(DocumentKind, CodedCatalogAdmin)
