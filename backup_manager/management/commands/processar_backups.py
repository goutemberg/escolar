from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from backup_manager.models import Backup
from backup_manager.services import execute_backup


class Command(BaseCommand):
    help = "Cria um backup automático diário e processa " "as solicitações pendentes."

    def add_arguments(self, parser):
        parser.add_argument(
            "--sem-automatico",
            action="store_true",
            help=(
                "Não cria um novo backup automático; "
                "processa apenas os backups pendentes."
            ),
        )

    def handle(self, *args, **options):
        sem_automatico = options["sem_automatico"]

        if not sem_automatico:
            self._criar_backup_automatico_se_necessario()

        backups_pendentes = list(
            Backup.objects.filter(status=Backup.Status.PENDENTE).order_by("criado_em")
        )

        if not backups_pendentes:
            self.stdout.write(
                self.style.WARNING("Não existem backups pendentes para processar.")
            )
            return

        self.stdout.write(
            f"Backups pendentes encontrados: " f"{len(backups_pendentes)}"
        )

        total_sucesso = 0
        total_falha = 0

        for backup in backups_pendentes:
            self.stdout.write(
                f"Iniciando backup #{backup.pk} " f"({backup.get_tipo_display()})..."
            )

            sucesso = execute_backup(backup)

            if sucesso:
                total_sucesso += 1

                self.stdout.write(self.style.SUCCESS(f"Backup #{backup.pk} concluído."))
            else:
                total_falha += 1

                backup.refresh_from_db()

                self.stderr.write(
                    self.style.ERROR(
                        f"Backup #{backup.pk} falhou: "
                        f"{backup.mensagem_erro or 'Erro não informado.'}"
                    )
                )

        self.stdout.write("")
        self.stdout.write(
            f"Resultado: {total_sucesso} concluído(s), " f"{total_falha} falha(s)."
        )

        if total_falha:
            raise SystemExit(1)

    def _criar_backup_automatico_se_necessario(self):
        """
        Evita criar mais de um backup automático em um período
        de 24 horas, mesmo que o Cron Job seja executado novamente.
        """
        agora = timezone.now()
        limite = agora - timedelta(hours=24)

        with transaction.atomic():
            backup_recente = (
                Backup.objects.select_for_update()
                .filter(
                    tipo=Backup.Tipo.AUTOMATICO,
                    criado_em__gte=limite,
                )
                .exists()
            )

            if backup_recente:
                self.stdout.write(
                    "Já existe um backup automático registrado " "nas últimas 24 horas."
                )
                return

            Backup.objects.create(
                tipo=Backup.Tipo.AUTOMATICO,
                status=Backup.Status.PENDENTE,
            )

            self.stdout.write(
                self.style.SUCCESS("Solicitação de backup automático registrada.")
            )
