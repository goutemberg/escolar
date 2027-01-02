from django.conf import settings
from django.db import models


class EmissaoDeclaracao(models.Model):
    TIPOS = [
        ("frequencia_bolsa", "Declaração de Frequência / Bolsa Menino"),
        ("quitacao_debitos", "Declaração de Quitação de Débitos"),
        ("imposto_renda", "Declaração de Imposto de Renda"),
        ("transferencia_provisoria", "Declaração de Transferência Provisória"),
    ]

    escola = models.ForeignKey("home.Escola", on_delete=models.CASCADE, related_name="declaracoes_emitidas")
    aluno = models.ForeignKey("home.Aluno", on_delete=models.PROTECT, related_name="declaracoes_emitidas")
    responsavel = models.ForeignKey(
        "home.Responsavel", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="declaracoes_emitidas"
    )
    tipo = models.CharField(max_length=40, choices=TIPOS)
    ano_referencia = models.PositiveIntegerField(null=True, blank=True)
    arquivo = models.FileField(upload_to="declaracoes/%Y/%m/")
    emitido_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    emitido_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-emitido_em"]

    def __str__(self):
        return f"{self.get_tipo_display()} - {self.aluno.nome} - {self.emitido_em:%d/%m/%Y}"
