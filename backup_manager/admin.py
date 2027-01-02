from django.contrib import admin

from .models import Backup


@admin.register(Backup)
class BackupAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "tipo",
        "status",
        "criado_em",
        "concluido_em",
        "tamanho_bytes",
        "solicitado_por",
    )

    list_filter = (
        "tipo",
        "status",
        "criado_em",
    )

    search_fields = (
        "nome_arquivo",
        "chave_armazenamento",
        "solicitado_por__username",
        "solicitado_por__email",
    )

    readonly_fields = (
        "tipo",
        "status",
        "criado_em",
        "concluido_em",
        "solicitado_por",
        "nome_arquivo",
        "chave_armazenamento",
        "tamanho_bytes",
        "checksum_sha256",
        "mensagem_erro",
    )

    ordering = ("-criado_em",)

    date_hierarchy = "criado_em"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
