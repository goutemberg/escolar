# ============================================================
# MATRÍCULAS
# ============================================================

import json

from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from home.decorators import role_required
from home.models import Aluno, AnoLetivo, Matricula, Turma
from home.utils import get_ano_ativo

# ============================================================
# ANO LETIVO DE DESTINO DA MATRÍCULA
# ============================================================


def _get_ano_letivo_destino_matricula():
    """
    Retorna o próximo ano civil para novas matrículas.

    Cria o registro de AnoLetivo apenas se ainda não existir.
    Esse registro não abre nem ativa o ano letivo.
    """
    ano_destino = timezone.localdate().year + 1

    campos_ano_letivo = {campo.name for campo in AnoLetivo._meta.fields}

    defaults = {}

    # O ano futuro deve nascer inativo e não encerrado,
    # caso esses campos existam no modelo.
    if "ativo" in campos_ano_letivo:
        defaults["ativo"] = False

    if "encerrado" in campos_ano_letivo:
        defaults["encerrado"] = False

    ano_letivo, _ = AnoLetivo.objects.get_or_create(
        ano=ano_destino,
        defaults=defaults,
    )

    return ano_letivo


# ============================================================
# LISTAGEM DE MATRÍCULAS
# ============================================================


@login_required
@role_required(["diretor", "coordenador"])
def listar_matriculas(request):

    escola = request.escola
    ano_letivo_ativo = get_ano_ativo()

    # Por padrão, a listagem de matrículas mostra o próximo ano letivo,
    # que é o destino das novas matrículas. O ano ativo da escola não
    # é alterado. Um ano específico pode ser solicitado pela query string.
    ano_ativo = _get_ano_letivo_destino_matricula()

    ano_param = request.GET.get("ano_letivo_ano")
    if ano_param and str(ano_param).isdigit():
        ano_solicitado = AnoLetivo.objects.filter(ano=int(ano_param)).first()
        if ano_solicitado:
            ano_ativo = ano_solicitado

    matriculas = []
    turmas = []

    if ano_ativo:

        matriculas = (
            Matricula.objects.filter(
                ano_letivo=ano_ativo,
                aluno__escola=escola,
            )
            .select_related(
                "aluno",
                "turma",
                "ano_letivo",
            )
            .order_by("aluno__nome")
        )

        turmas = Turma.objects.filter(
            escola=escola,
            ano_letivo=ano_ativo,
        ).order_by("nome")

    return render(
        request,
        "pages/listar_matriculas.html",
        {
            "ano_ativo": ano_ativo,
            "ano_letivo_ativo": ano_letivo_ativo,
            "matriculas": matriculas,
            "turmas": turmas,
        },
    )


# ============================================================
# NOVA MATRÍCULA - TELA
# ============================================================


@login_required
@role_required(["diretor", "coordenador"])
def nova_matricula(request):

    escola = request.escola

    # A nova matrícula é destinada ao próximo ano civil.
    # O registro é criado/reutilizado sem abrir ou ativar o ano.
    ano_letivo_destino = _get_ano_letivo_destino_matricula()

    alunos = Aluno.objects.filter(
        escola=escola,
        ativo=True,
    ).order_by("nome")

    # Só lista turmas que já estejam cadastradas para o ano de destino.
    turmas = Turma.objects.filter(
        escola=escola,
        ano_letivo=ano_letivo_destino,
    ).order_by("nome")

    return render(
        request,
        "pages/nova_matricula.html",
        {
            "ano_ativo": get_ano_ativo(),
            "ano_letivo_matricula": ano_letivo_destino,
            "ano_letivo_ano": ano_letivo_destino.ano,
            "alunos": alunos,
            "turmas": turmas,
        },
    )


# ============================================================
# SALVAR MATRÍCULA
# ============================================================


@login_required
@role_required(["diretor", "coordenador"])
@require_POST
def salvar_matricula(request):

    escola = request.escola

    # --------------------------------------------------------
    # 1. Ler JSON e validar o ano de destino
    # --------------------------------------------------------

    # --------------------------------------------------------
    # 2. Ler JSON
    # --------------------------------------------------------

    try:

        data = json.loads(request.body or "{}")

    except (json.JSONDecodeError, TypeError):

        return JsonResponse(
            {
                "success": False,
                "mensagem": "Dados da matrícula inválidos.",
            },
            status=400,
        )

    aluno_id = data.get("aluno_id")
    turma_id = data.get("turma_id")
    ano_informado = data.get("ano_letivo_ano")

    ano_destino = timezone.localdate().year + 1

    try:
        ano_informado = int(ano_informado)
    except (TypeError, ValueError):
        return JsonResponse(
            {
                "success": False,
                "mensagem": "Ano letivo de destino inválido.",
            },
            status=400,
        )

    if ano_informado != ano_destino:
        return JsonResponse(
            {
                "success": False,
                "mensagem": (
                    f"As novas matrículas devem ser destinadas "
                    f"ao ano letivo {ano_destino}."
                ),
            },
            status=400,
        )

    # Cria/reutiliza o próximo ano sem ativá-lo.
    ano_letivo = _get_ano_letivo_destino_matricula()

    # --------------------------------------------------------
    # 3. Validar aluno
    # --------------------------------------------------------

    if not aluno_id:

        return JsonResponse(
            {
                "success": False,
                "mensagem": "Aluno não informado.",
            },
            status=400,
        )

    # --------------------------------------------------------
    # 4. Buscar aluno dentro da escola
    # --------------------------------------------------------

    aluno = get_object_or_404(
        Aluno,
        id=aluno_id,
        escola=escola,
        ativo=True,
    )

    # --------------------------------------------------------
    # 5. Buscar turma somente se informada
    # --------------------------------------------------------

    turma = None

    if turma_id:

        turma = get_object_or_404(
            Turma,
            id=turma_id,
            escola=escola,
            ano_letivo=ano_letivo,
        )

    # --------------------------------------------------------
    # 6. Verificar se já existe matrícula nesse ano
    # --------------------------------------------------------

    matricula_existente = (
        Matricula.objects.filter(
            aluno=aluno,
            ano_letivo=ano_letivo,
        )
        .select_related("turma")
        .first()
    )

    if matricula_existente:

        turma_existente = (
            matricula_existente.turma.nome
            if matricula_existente.turma
            else "não definida"
        )

        return JsonResponse(
            {
                "success": False,
                "mensagem": (
                    f"O aluno {aluno.nome} já possui uma matrícula "
                    f"para o ano letivo {ano_letivo.ano}, "
                    f"na turma {turma_existente}."
                ),
            },
            status=409,
        )

    # --------------------------------------------------------
    # 7. Criar matrícula
    # --------------------------------------------------------

    try:

        with transaction.atomic():

            aluno_ja_esta_na_turma = False

            if turma:

                aluno_ja_esta_na_turma = turma.alunos.filter(id=aluno.id).exists()

            matricula = Matricula.objects.create(
                aluno=aluno,
                ano_letivo=ano_letivo,
                turma=turma,
                data_matricula=timezone.now().date(),
                status="ATIVA",
            )

            if turma:

                aluno.turmas.add(turma)

    except IntegrityError:

        return JsonResponse(
            {
                "success": False,
                "mensagem": (
                    f"O aluno {aluno.nome} já possui uma matrícula "
                    f"para o ano letivo {ano_letivo.ano}."
                ),
            },
            status=409,
        )

    # --------------------------------------------------------
    # 8. Mensagem de sucesso
    # --------------------------------------------------------

    if not turma:

        mensagem = (
            f"Matrícula de {aluno.nome} realizada com sucesso "
            f"para o ano letivo {ano_letivo.ano}. "
            f"A turma ainda não foi definida."
        )

    elif aluno_ja_esta_na_turma:

        mensagem = (
            f"Matrícula de {aluno.nome} realizada com sucesso "
            f"para o ano letivo {ano_letivo.ano}. "
            f"O aluno já estava vinculado à turma "
            f"{turma.nome}."
        )

    else:

        mensagem = (
            f"Matrícula de {aluno.nome} realizada com sucesso "
            f"para o ano letivo {ano_letivo.ano}. "
            f"O aluno foi vinculado à turma {turma.nome}."
        )

    # --------------------------------------------------------
    # 9. Retorno de sucesso
    # --------------------------------------------------------

    return JsonResponse(
        {
            "success": True,
            "mensagem": mensagem,
            "matricula_id": matricula.id,
            "aluno_id": aluno.id,
            "turma_id": turma.id if turma else None,
            "ano_letivo": ano_letivo.ano,
            "aluno_ja_estava_na_turma": aluno_ja_esta_na_turma,
        },
        status=201,
    )


# ============================================================
# VISUALIZAR MATRÍCULA
# ============================================================


@login_required
@role_required(["diretor", "coordenador"])
def visualizar_matricula(request, matricula_id):

    escola = request.escola
    ano_ativo = get_ano_ativo()

    matricula = get_object_or_404(
        Matricula.objects.select_related(
            "aluno",
            "turma",
            "ano_letivo",
        ),
        id=matricula_id,
        aluno__escola=escola,
    )

    return render(
        request,
        "pages/visualizar_matricula.html",
        {
            "ano_ativo": matricula.ano_letivo,
            "ano_letivo_ativo": ano_ativo,
            "matricula": matricula,
        },
    )


# ============================================================
# EDITAR MATRÍCULA - TELA
# ============================================================


@login_required
@role_required(["diretor", "coordenador"])
def editar_matricula(request, matricula_id):

    escola = request.escola
    ano_ativo = get_ano_ativo()

    matricula = get_object_or_404(
        Matricula.objects.select_related(
            "aluno",
            "turma",
            "ano_letivo",
        ),
        id=matricula_id,
        aluno__escola=escola,
    )

    turmas = Turma.objects.filter(
        escola=escola,
        ano_letivo=matricula.ano_letivo,
    ).order_by("nome")

    return render(
        request,
        "pages/editar_matricula.html",
        {
            "ano_ativo": matricula.ano_letivo,
            "ano_letivo_ativo": ano_ativo,
            "matricula": matricula,
            "turmas": turmas,
        },
    )


# ============================================================
# SALVAR EDIÇÃO DA MATRÍCULA
# ============================================================


@login_required
@role_required(["diretor", "coordenador"])
@require_POST
def salvar_edicao_matricula(request, matricula_id):

    escola = request.escola
    # --------------------------------------------------------
    # 1. Buscar matrícula independentemente do ano ativo
    # --------------------------------------------------------

    matricula = get_object_or_404(
        Matricula.objects.select_related(
            "aluno",
            "turma",
            "ano_letivo",
        ),
        id=matricula_id,
        aluno__escola=escola,
    )

    # --------------------------------------------------------
    # 3. Ler JSON
    # --------------------------------------------------------

    try:

        data = json.loads(request.body or "{}")

    except (json.JSONDecodeError, TypeError):

        return JsonResponse(
            {
                "success": False,
                "mensagem": "Dados da matrícula inválidos.",
            },
            status=400,
        )

    status_matricula = (data.get("status") or "").strip().upper()
    observacao = (data.get("observacao") or "").strip()

    # --------------------------------------------------------
    # 4. Validar status
    # --------------------------------------------------------

    status_validos = {
        "ATIVA",
        "CONCLUIDA",
        "TRANSFERIDA",
        "CANCELADA",
    }

    if status_matricula not in status_validos:

        return JsonResponse(
            {
                "success": False,
                "mensagem": "Status de matrícula inválido.",
            },
            status=400,
        )

    # --------------------------------------------------------
    # 5. Atualizar matrícula
    #
    # A turma NÃO é alterada aqui.
    #
    # Alterações de turma/turno devem ocorrer exclusivamente
    # através do fluxo de transferência interna do aluno.
    # --------------------------------------------------------

    try:

        with transaction.atomic():

            matricula.status = status_matricula
            matricula.observacao = observacao

            matricula.save(
                update_fields=[
                    "status",
                    "observacao",
                    "atualizado_em",
                ]
            )

    except IntegrityError:

        return JsonResponse(
            {
                "success": False,
                "mensagem": ("Não foi possível atualizar " "a matrícula."),
            },
            status=409,
        )

    # --------------------------------------------------------
    # 6. Retorno
    # --------------------------------------------------------

    return JsonResponse(
        {
            "success": True,
            "mensagem": (
                f"Matrícula de {matricula.aluno.nome} " "atualizada com sucesso."
            ),
            "matricula_id": matricula.id,
            "turma_id": (matricula.turma_id if matricula.turma_id else None),
            "status": matricula.status,
        },
        status=200,
    )


@login_required
@role_required(["diretor", "coordenador"])
def declaracao_matrícula(request, matricula_id):

    escola = request.escola

    matricula = get_object_or_404(
        Matricula.objects.select_related(
            "aluno",
            "ano_letivo",
            "turma",
        ),
        id=matricula_id,
        aluno__escola=escola,
    )

    return render(
        request,
        "pages/declaracao_de_matrícula.html",
        {
            "matricula": matricula,
            "escola": escola,
        },
    )
