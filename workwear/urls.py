from django.urls import path

from . import views

app_name = "workwear"
urlpatterns = [
    path("", views.registry, name="registry"),
    path("new/", views.create, name="create"),
    path("<int:pk>/", views.detail, name="detail"),
    path("<int:pk>/employees/", views.employee_options, name="employee_options"),
    path("<int:pk>/preview/", views.preview, name="preview"),
    path("<int:pk>/add/", views.add, name="add"),
    path("<int:pk>/remove/", views.remove, name="remove"),
    path("<int:pk>/register/", views.register, name="register"),
    path("<int:pk>/delete/", views.delete, name="delete"),
    path(
        "employees/<int:pk>/history/", views.employee_history, name="employee_history"
    ),
]
