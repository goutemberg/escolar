from django.urls import path

from . import views

app_name = "backup_manager"

urlpatterns = [
    path("", views.lista_backups, name="lista_backups"),
    path("status/", views.status_backup, name="status_backup"),
    path(
        "criar/",
        views.criar_backup_manual,
        name="criar_backup_manual",
    ),
    path(
        "restaurar/<int:backup_id>/",
        views.restaurar_backup,
        name="restaurar_backup",
    ),
]
