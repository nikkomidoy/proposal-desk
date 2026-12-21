from django.contrib import admin
from django.urls import include, path

from desk import views

urlpatterns = [
    path("healthz", views.healthz),
    path("readyz", views.readyz),
    path("admin/", admin.site.urls),
    path("api/", include("desk.urls")),
    path("oauth/upwork/callback", views.upwork_callback, name="upwork-callback"),
    path("", views.app, name="app"),
]
