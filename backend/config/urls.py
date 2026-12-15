from django.urls import path

from routing import views

urlpatterns = [
    path("api/health", views.health),
    path("api/geocode", views.geocode_search),
    path("api/plan", views.plan),
    path("api/heatmap", views.heatmap),
    path("", views.index),
]
