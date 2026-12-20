"""Связь самостоятельного архива с рабочими процессами на уровне URL."""

from django.urls import path

from activity import document_views, views
from documents import views as archive_views

app_name = "documents"
urlpatterns = [
    path("", archive_views.document_list, name="document_list"),
    path("new/", document_views.document_create, name="document_create"),
    path("<int:pk>/", views.document_detail, name="document_detail"),
    path(
        "<int:pk>/preview/",
        archive_views.document_download,
        {"preview": True},
        name="document_preview",
    ),
    path(
        "<int:pk>/download/",
        archive_views.document_download,
        name="document_download",
    ),
    path("<int:pk>/edit/", document_views.document_edit, name="document_edit"),
    path(
        "<int:previous_pk>/revision/",
        document_views.document_create,
        name="document_revision",
    ),
]
