from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from .models import Backup


def backup_admin_required(view_func):
    """
    Restringe o gerenciamento de backups aos usuários que
    pertencem ao perfil DIRETOR do Escolinha.
    """

    @login_required
    @wraps(view_func)
    def wrapped_view(request, *args, **kwargs):
        usuario = request.user

        if not usuario.groups.filter(name__iexact="DIRETOR").exists():
            raise PermissionDenied(
                "Você não tem permissão para gerenciar backups. "
                "Apenas usuários com o perfil Diretor podem acessar."
            )

        return view_func(request, *args, **kwargs)

    return wrapped_view


@backup_admin_required
@require_http_methods(["GET"])
def lista_backups(request):
    """
    Exibe o histórico de backups em ordem cronológica decrescente.
    """

    backups_queryset = Backup.objects.select_related("solicitado_por").order_by(
        "-criado_em"
    )

    paginator = Paginator(backups_queryset, 20)
    pagina = request.GET.get("page", 1)
    backups = paginator.get_page(pagina)

    context = {
        "backups": backups,
        "total_backups": backups_queryset.count(),
        "backup_em_andamento": Backup.objects.filter(
            status=Backup.Status.EM_ANDAMENTO
        ).exists(),
        "backup_pendente": Backup.objects.filter(
            status=Backup.Status.PENDENTE
        ).exists(),
        "backup_ativo": Backup.objects.filter(
            status__in=[Backup.Status.PENDENTE, Backup.Status.EM_ANDAMENTO]
        ).order_by("criado_em").first(),
    }

    return render(
        request,
        "backup_manager/lista_backups.html",
        context,
    )


@backup_admin_required
@require_POST
def criar_backup_manual(request):
    """
    Registra uma solicitação de backup manual.

    A geração do arquivo será executada pelo processo de backup externo,
    nunca dentro da requisição do servidor web.
    """

    if request.POST.get("confirmar_backup") != "1":
        messages.warning(
            request,
            "Confirme a solicitação para criar um backup manual.",
        )
        return redirect("backup_manager:lista_backups")

    with transaction.atomic():
        backup_ativo = Backup.objects.filter(
            status__in=[
                Backup.Status.PENDENTE,
                Backup.Status.EM_ANDAMENTO,
            ]
        ).exists()

        if backup_ativo:
            messages.info(
                request,
                "Já existe um backup pendente ou em andamento. "
                "Aguarde sua conclusão antes de solicitar outro.",
            )
            return redirect("backup_manager:lista_backups")

        Backup.objects.create(
            tipo=Backup.Tipo.MANUAL,
            status=Backup.Status.PENDENTE,
            solicitado_por=request.user,
        )

    messages.success(
        request,
        "Solicitação de backup manual registrada. "
        "Ela será processada pela rotina de backup.",
    )

    return redirect("backup_manager:lista_backups")


@backup_admin_required
@require_http_methods(["GET", "POST"])
def restaurar_backup(request, backup_id):
    """
    Endpoint de restauração mantido bloqueado até existir um fluxo seguro.

    A restauração não deve executar pg_restore dentro de um worker web.
    Será implementada por um processo separado, com validação e confirmação.
    """

    backup = get_object_or_404(
        Backup,
        pk=backup_id,
        status=Backup.Status.CONCLUIDO,
    )

    messages.warning(
        request,
        (
            f"O backup #{backup.pk} foi localizado, mas a restauração "
            "ainda não está habilitada. Ela será disponibilizada após "
            "a implementação do processo seguro de restauração."
        ),
    )

    return redirect("backup_manager:lista_backups")


@backup_admin_required
@require_http_methods(["GET"])
def status_backup(request):
    """
    Retorna o estado do backup pendente/em andamento para polling da interface.
    Não expõe dados do arquivo, credenciais ou detalhes de conexão.
    """
    backup = (
        Backup.objects.filter(
            status__in=[Backup.Status.PENDENTE, Backup.Status.EM_ANDAMENTO]
        )
        .order_by("criado_em")
        .first()
    )

    if backup:
        return JsonResponse({
            "ativo": True,
            "id": backup.pk,
            "status": backup.status,
            "progresso": backup.progresso_percentual,
            "etapa": backup.etapa_atual or (
                "Aguardando processamento"
                if backup.status == Backup.Status.PENDENTE
                else "Preparando backup"
            ),
        })

    ultimo = Backup.objects.order_by("-criado_em").first()
    return JsonResponse({
        "ativo": False,
        "id": ultimo.pk if ultimo else None,
        "status": ultimo.status if ultimo else None,
        "progresso": ultimo.progresso_percentual if ultimo else 0,
        "etapa": ultimo.etapa_atual if ultimo else "",
    })
