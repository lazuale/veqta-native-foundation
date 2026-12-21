from django.urls import path

from . import document_views, request_views, views, work_views

app_name = "activity"
urlpatterns = [
    path("works/", views.work_list, name="work_list"),
    path("works/new/", work_views.work_create, name="work_create"),
    path("works/done/", work_views.work_create, {"completed": True}, name="work_done"),
    path("works/<int:pk>/", views.work_detail, name="work_detail"),
    path("works/<int:pk>/edit/", work_views.work_edit, name="work_edit"),
    path("works/<int:pk>/claim/", work_views.work_claim, name="work_claim"),
    path("works/<int:pk>/assign/", work_views.work_assign, name="work_assign"),
    path("works/<int:pk>/note/", work_views.work_note, name="work_note"),
    path("works/<int:pk>/complete/", work_views.work_complete, name="work_complete"),
    path("works/<int:pk>/cancel/", work_views.work_cancel, name="work_cancel"),
    path("works/<int:pk>/reopen/", work_views.work_reopen, name="work_reopen"),
    path("works/<int:pk>/attention/", work_views.work_attention, name="work_attention"),
    path(
        "works/<int:pk>/requests/new/",
        request_views.request_create,
        name="request_create",
    ),
    path(
        "works/<int:pk>/requests/<int:request_pk>/answer/",
        request_views.request_answer,
        name="request_answer",
    ),
    path(
        "works/<int:pk>/requests/<int:request_pk>/contact/",
        request_views.request_contact,
        name="request_contact",
    ),
    path(
        "works/<int:pk>/requests/<int:request_pk>/control/",
        request_views.request_control,
        name="request_control",
    ),
    path(
        "works/<int:pk>/requests/<int:request_pk>/cancel/",
        request_views.request_cancel,
        name="request_cancel",
    ),
    path(
        "works/<int:pk>/requests/<int:request_pk>/correct/",
        request_views.request_correct,
        name="request_correct",
    ),
    path(
        "works/<int:pk>/history/<int:entry_pk>/correct/",
        work_views.history_correct,
        name="history_correct",
    ),
    path(
        "works/<int:pk>/attach/<str:purpose>/existing/",
        document_views.attachment_create,
        name="attachment_create",
    ),
    path(
        "works/<int:work_pk>/attach/<str:purpose>/new/",
        document_views.attachment_upload,
        name="attachment_upload",
    ),
    path(
        "works/<int:pk>/attachment/<int:link_pk>/correct/",
        document_views.attachment_correct,
        name="attachment_correct",
    ),
    path("control/", views.control, name="control"),
]
