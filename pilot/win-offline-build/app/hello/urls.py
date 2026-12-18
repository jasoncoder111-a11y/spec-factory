"""T-04 시험 앱 주소."""

from django.urls import path

from hello import views

urlpatterns = [
    path("", views.index),
    path("health/", views.health),
]
