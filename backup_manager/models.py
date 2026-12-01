from django.conf import settings
from django.db import models


class Backup(models.Model):
    class Tipo(models.TextChoices):
        AUTOMATICO = "automatico", "Automático"
        MANUAL = "manual", "Manual"

    class Status(models.TextChoices):
        PENDENTE = "pendente", "Pendente"
        EM_ANDAMENTO = "em_andamento", "Em andamento"
        CONCLUIDO = "concluido", "Concluído"
        FALHOU = "falhou", "Falhou"

    tipo = models.CharField(
        max_length=20,
        choices=Tipo.choices,
        default=Tipo.AUTOMATICO,
        verbose_name="Tipo de backup",
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDENTE,
        verbose_name="Status",
    )

    criado_em = models.DateTimeField(
        auto_now_add=True,
        verbose_name="Criado em",
    )

    concluido_em = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Concluído em",
    )

    solicitado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="backups_solicitados",
        verbose_name="Solicitado por",
    )

    nome_arquivo = models.CharField(
        max_length=255,
        blank=True,
        verbose_name="Nome do arquivo",
    )

    chave_armazenamento = models.CharField(
        max_length=500,
        blank=True,
        verbose_name="Chave no armazenamento",
    )

    tamanho_bytes = models.BigIntegerField(
        null=True,
        blank=True,
        verbose_name="Tamanho em bytes",
    )

    checksum_sha256 = models.CharField(
        max_length=64,
        blank=True,
        verbose_name="Checksum SHA-256",
    )

    progresso_percentual = models.PositiveSmallIntegerField(
        default=0,
        verbose_name="Progresso (%)",
    )

    etapa_atual = models.CharField(
        max_length=120,
        blank=True,
        default="",
        verbose_name="Etapa atual",
    )

    mensagem_erro = models.TextField(
        blank=True,
        verbose_name="Mensagem de erro",
    )

    class Meta:
        verbose_name = "Backup"
        verbose_name_plural = "Backups"
        ordering = ["-criado_em"]
        indexes = [
            models.Index(
                fields=["status", "criado_em"],
                name="backup_status_criado_idx",
            ),
            models.Index(
                fields=["tipo", "criado_em"],
                name="backup_tipo_criado_idx",
            ),
        ]

    def __str__(self):
        return f"Backup {self.pk} - {self.get_status_display()}"
