import hashlib
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import boto3
from django.db import transaction
from django.utils import timezone

from .models import Backup

# Tempo máximo permitido para o pg_dump.
PG_DUMP_TIMEOUT_SECONDS = 30 * 60

# Tamanho dos blocos usados no cálculo do checksum.
CHECKSUM_CHUNK_SIZE = 1024 * 1024
PROGRESS_UPDATE_BYTES = 1024 * 1024
PROGRESS_UPDATE_SECONDS = 1.0


class BackupError(Exception):
    """Erro controlado durante a execução de um backup."""


def _get_database_connection():
    """
    Extrai os dados de conexão PostgreSQL da configuração do Django.

    A senha não é incluída nos argumentos do processo nem nas mensagens
    de erro retornadas ao usuário.
    """
    database_url = os.environ.get("DATABASE_URL")

    if not database_url:
        raise BackupError("A variável DATABASE_URL não está configurada.")

    parsed = urlparse(database_url)

    if parsed.scheme not in ("postgres", "postgresql"):
        raise BackupError("A rotina de backup exige uma conexão PostgreSQL.")

    database_name = unquote(parsed.path.lstrip("/"))

    if not database_name:
        raise BackupError("Não foi possível identificar o nome do banco de dados.")

    query_params = parse_qs(parsed.query)

    connection = {
        "host": parsed.hostname or "",
        "port": str(parsed.port or 5432),
        "user": unquote(parsed.username or ""),
        "password": unquote(parsed.password or ""),
        "dbname": database_name,
        "sslmode": query_params.get("sslmode", [""])[0],
        "connect_timeout": query_params.get("connect_timeout", ["30"])[0],
    }

    if not connection["user"]:
        raise BackupError("Não foi possível identificar o usuário do banco.")

    return connection


def _get_storage_client():
    """
    Cria cliente S3 compatível com Cloudflare R2 ou outro storage S3.

    Variáveis necessárias:
    BACKUP_STORAGE_ENDPOINT
    BACKUP_STORAGE_BUCKET
    BACKUP_STORAGE_ACCESS_KEY
    BACKUP_STORAGE_SECRET_KEY

    BACKUP_STORAGE_REGION é opcional; o padrão é 'auto'.
    """
    endpoint_url = os.environ.get("BACKUP_STORAGE_ENDPOINT")
    access_key = os.environ.get("BACKUP_STORAGE_ACCESS_KEY")
    secret_key = os.environ.get("BACKUP_STORAGE_SECRET_KEY")
    region_name = os.environ.get("BACKUP_STORAGE_REGION", "auto")

    if not all([endpoint_url, access_key, secret_key]):
        raise BackupError(
            "As credenciais do armazenamento de backup " "não estão configuradas."
        )

    return boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        region_name=region_name,
    )


def _get_storage_bucket():
    """
    Retorna o nome do bucket configurado para os backups.
    """
    bucket = os.environ.get("BACKUP_STORAGE_BUCKET")

    if not bucket:
        raise BackupError("A variável BACKUP_STORAGE_BUCKET não está configurada.")

    return bucket


def _calculate_sha256(file_path):
    """
    Calcula SHA-256 lendo o arquivo em blocos para evitar
    carregar o dump inteiro na memória.
    """
    sha256 = hashlib.sha256()

    with open(file_path, "rb") as file:
        while True:
            chunk = file.read(CHECKSUM_CHUNK_SIZE)

            if not chunk:
                break

            sha256.update(chunk)

    return sha256.hexdigest()


def _build_backup_filename(backup):
    """
    Gera um nome único para o arquivo de backup.
    """
    timestamp = timezone.now().strftime("%Y%m%d_%H%M%S")

    return f"escolinha_backup_{timestamp}_{backup.pk}.dump"


def _build_storage_key(backup, filename):
    """
    Organiza os backups por ano e mês no armazenamento externo.
    """
    criado_em = backup.criado_em or timezone.now()

    return f"backups/{criado_em:%Y/%m}/{filename}"


def _run_pg_dump(file_path):
    """
    Executa pg_dump no formato custom do PostgreSQL.

    O formato custom possui compressão interna e é adequado
    para restauração com pg_restore.
    """
    connection = _get_database_connection()

    command = [
        "/usr/lib/postgresql/18/bin/pg_dump",
        "--format=custom",
        "--no-owner",
        "--no-acl",
        "--file",
        str(file_path),
        "--host",
        connection["host"],
        "--port",
        connection["port"],
        "--username",
        connection["user"],
        "--dbname",
        connection["dbname"],
    ]

    environment = os.environ.copy()

    # A senha é transmitida por variável de ambiente,
    # nunca como argumento visível na linha de comando.
    environment["PGPASSWORD"] = connection["password"]

    # O timeout de conexão é configurado por variável de ambiente
    # do cliente PostgreSQL, não como argumento do pg_dump.
    environment["PGCONNECT_TIMEOUT"] = connection["connect_timeout"]

    if connection["sslmode"]:
        environment["PGSSLMODE"] = connection["sslmode"]

    try:
        result = subprocess.run(
            command,
            env=environment,
            capture_output=True,
            text=True,
            timeout=PG_DUMP_TIMEOUT_SECONDS,
            check=False,
        )

    except FileNotFoundError as exc:
        raise BackupError(
            "O executável pg_dump não foi encontrado no ambiente."
        ) from exc

    except subprocess.TimeoutExpired as exc:
        raise BackupError("O pg_dump excedeu o tempo máximo de execução.") from exc

    if result.returncode != 0:
        error_detail = (
            result.stderr.strip()
            if result.stderr
            else "Erro não especificado pelo PostgreSQL."
        )

        raise BackupError(f"Falha ao gerar o dump do banco: {error_detail[:1000]}")

    backup_file = Path(file_path)

    if not backup_file.exists():
        raise BackupError("O pg_dump terminou sem gerar o arquivo esperado.")

    if backup_file.stat().st_size == 0:
        raise BackupError("O arquivo de backup foi gerado vazio.")


def _update_backup_progress(backup_id, percentage, stage):
    """
    Atualiza progresso/etapa sem manter transação aberta durante operações longas.
    """
    percentage = max(0, min(100, int(percentage)))
    Backup.objects.filter(
        pk=backup_id,
        status=Backup.Status.EM_ANDAMENTO,
    ).update(
        progresso_percentual=percentage,
        etapa_atual=stage[:120],
    )


class _UploadProgress:
    """
    Callback do boto3: acompanha bytes enviados ao R2 e grava progresso
    periodicamente para evitar excesso de consultas ao banco.
    """
    def __init__(self, backup_id, total_bytes):
        self.backup_id = backup_id
        self.total_bytes = max(int(total_bytes or 0), 1)
        self.transferred = 0
        self.last_saved_bytes = 0
        self.last_saved_at = time.monotonic()
        self.lock = threading.Lock()

    def __call__(self, bytes_amount):
        with self.lock:
            self.transferred += int(bytes_amount or 0)
            now = time.monotonic()

            if (
                self.transferred - self.last_saved_bytes < PROGRESS_UPDATE_BYTES
                and now - self.last_saved_at < PROGRESS_UPDATE_SECONDS
                and self.transferred < self.total_bytes
            ):
                return

            ratio = min(self.transferred / self.total_bytes, 1.0)
            percentage = 40 + int(ratio * 55)
            _update_backup_progress(
                self.backup_id,
                percentage,
                f"Enviando backup para armazenamento seguro ({int(ratio * 100)}%)",
            )
            self.last_saved_bytes = self.transferred
            self.last_saved_at = now


def execute_backup(backup):
    """
    Executa e armazena um backup previamente registrado.

    O registro deve estar com status PENDENTE.

    Retorna:
        True  - backup concluído
        False - backup não executado ou falhou
    """
    # Marca o backup como em andamento de forma protegida.
    with transaction.atomic():
        backup_locked = (
            Backup.objects.select_for_update()
            .filter(
                pk=backup.pk,
                status=Backup.Status.PENDENTE,
            )
            .first()
        )

        if not backup_locked:
            return False

        backup_locked.status = Backup.Status.EM_ANDAMENTO
        backup_locked.mensagem_erro = ""
        backup_locked.progresso_percentual = 5
        backup_locked.etapa_atual = "Preparando backup"

        backup_locked.save(
            update_fields=[
                "status",
                "mensagem_erro",
                "progresso_percentual",
                "etapa_atual",
            ]
        )

    try:
        with tempfile.TemporaryDirectory(
            prefix="escolinha_backup_"
        ) as temporary_directory:

            filename = _build_backup_filename(backup_locked)

            file_path = Path(temporary_directory) / filename

            # 1. Gera o dump do PostgreSQL. O pg_dump não informa uma
            # porcentagem confiável, então exibimos uma etapa indeterminada.
            _update_backup_progress(
                backup_locked.pk, 10, "Gerando cópia do banco de dados"
            )
            _run_pg_dump(file_path)
            _update_backup_progress(
                backup_locked.pk, 30, "Cópia do banco gerada"
            )

            # 2. Calcula tamanho e checksum.
            file_size = file_path.stat().st_size
            checksum = _calculate_sha256(file_path)
            _update_backup_progress(
                backup_locked.pk, 38, "Validando integridade do arquivo"
            )

            # 3. Prepara o armazenamento externo.
            storage_client = _get_storage_client()
            bucket = _get_storage_bucket()

            storage_key = _build_storage_key(
                backup_locked,
                filename,
            )

            # 4. Envia o arquivo ao storage. O callback acompanha bytes
            # transferidos e atualiza a barra em porcentagem aproximada.
            _update_backup_progress(
                backup_locked.pk, 40, "Iniciando envio ao armazenamento seguro"
            )
            upload_progress = _UploadProgress(backup_locked.pk, file_size)
            storage_client.upload_file(
                str(file_path),
                bucket,
                storage_key,
                ExtraArgs={
                    "ContentType": "application/octet-stream",
                    "Metadata": {
                        "backup-id": str(backup_locked.pk),
                        "sha256": checksum,
                    },
                },
                Callback=upload_progress,
            )
            _update_backup_progress(
                backup_locked.pk, 97, "Finalizando e registrando backup"
            )

        # 5. Registra a conclusão somente após o upload.
        with transaction.atomic():
            backup_locked = Backup.objects.select_for_update().get(pk=backup_locked.pk)

            backup_locked.status = Backup.Status.CONCLUIDO
            backup_locked.concluido_em = timezone.now()
            backup_locked.nome_arquivo = filename
            backup_locked.chave_armazenamento = storage_key
            backup_locked.tamanho_bytes = file_size
            backup_locked.checksum_sha256 = checksum
            backup_locked.mensagem_erro = ""
            backup_locked.progresso_percentual = 100
            backup_locked.etapa_atual = "Backup concluído com sucesso"

            backup_locked.save(
                update_fields=[
                    "status",
                    "concluido_em",
                    "nome_arquivo",
                    "chave_armazenamento",
                    "tamanho_bytes",
                    "checksum_sha256",
                    "mensagem_erro",
                    "progresso_percentual",
                    "etapa_atual",
                ]
            )

        return True

    except Exception as exc:
        # Registra falha sem interromper a aplicação web.
        error_message = str(exc).strip()

        if not error_message:
            error_message = "Erro inesperado durante o backup."

        with transaction.atomic():
            backup_locked = Backup.objects.select_for_update().get(pk=backup.pk)

            backup_locked.status = Backup.Status.FALHOU
            backup_locked.mensagem_erro = error_message[:2000]
            backup_locked.etapa_atual = "Backup falhou"

            backup_locked.save(
                update_fields=[
                    "status",
                    "mensagem_erro",
                    "etapa_atual",
                ]
            )

        return False
