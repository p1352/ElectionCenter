from django.urls import path

from polls import views

app_name = "polls"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("api/dashboard/", views.dashboard_data, name="dashboard_data"),
    path("api/update/", views.update_data, name="update_data"),
]
