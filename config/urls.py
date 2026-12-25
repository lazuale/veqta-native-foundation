from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path

from accounts.forms import LoginForm
from catalogs.card_views import address_options

from . import views

urlpatterns = [
    path(
        "catalogs/card-options/<str:collection>/",
        address_options,
        name="card_address_options",
    ),
    path("", views.home, name="home"),
    path(
        "login/",
        auth_views.LoginView.as_view(authentication_form=LoginForm),
        name="login",
    ),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("admin/", admin.site.urls),
    path("documents/", include("config.document_urls")),
    path("workwear/", include("workwear.urls")),
    path("", include("activity.urls")),
]
