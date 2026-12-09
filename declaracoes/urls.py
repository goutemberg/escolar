from django.urls import path
from . import views

app_name = "declaracoes"

urlpatterns = [
    path("", views.inicio, name="inicio"),
    path("emitir/<slug:codigo>/", views.emitir, name="emitir"),
    path(
        "aluno/<int:aluno_id>/responsaveis/",
        views.listar_responsaveis,
        name="listar_responsaveis",
    ),
    path("historico/", views.historico, name="historico"),
    path("arquivo/<int:pk>/", views.baixar, name="baixar"),
]
