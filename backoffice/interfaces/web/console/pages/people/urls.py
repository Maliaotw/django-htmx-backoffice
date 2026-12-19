from django.urls import path

from . import views

PREFIX = "settings/people/"
app_name = "people"

urlpatterns = [
    path("", views.PeopleListView.as_view(), name="list"),
    path("new/", views.StaffCreateView.as_view(), name="create"),
    path("<uuid:pk>/edit/", views.StaffEditView.as_view(), name="edit"),
    path("batch/", views.PeopleBatchView.as_view(), name="batch"),
    path("departments/", views.DepartmentsView.as_view(), name="departments"),
    path("roles/", views.RolesView.as_view(), name="roles"),
]
