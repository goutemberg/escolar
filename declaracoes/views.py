import calendar
import os
import re
from decimal import Decimal
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.files import File
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from docx import Document

from home.models import Aluno, Escola, Matricula, Responsavel, UserEscola
from .models import EmissaoDeclaracao

CODIGOS = {
    "frequencia_bolsa": "DECLARAÇÃO BOLSA MKENINO.docx",
    "quitacao_debitos": "DECLARAÇÃO DE  QUITAÇÃO  SIMPLES.docx",
    "imposto_renda": "DECLARAÇÃO IMPOSTO DE RENDA (4) (2).docx",
    "transferencia_provisoria": "DECLARACAO PROVISORIA FUNDAMENTAL.docx",
}
MESES = [
    "",
    "Janeiro",
    "Fevereiro",
    "Março",
    "Abril",
    "Maio",
    "Junho",
    "Julho",
    "Agosto",
    "Setembro",
    "Outubro",
    "Novembro",
    "Dezembro",
]


def _escola_do_usuario(user):
    escola = getattr(user, "escola", None)
    if escola:
        return escola
    vinculo = UserEscola.objects.filter(user=user).select_related("escola").first()
    return vinculo.escola if vinculo else None


def _modelos_financeiros():
    mensalidade = pagamento = None
    for model in apps.get_models():
        if model.__name__ == "Mensalidade":
            mensalidade = model
        elif model.__name__ == "Pagamento":
            pagamento = model
    if not mensalidade or not pagamento:
        raise RuntimeError(
            "Não foi possível localizar os modelos Mensalidade e Pagamento instalados."
        )
    return mensalidade, pagamento


def _responsavel_financeiro(aluno):
    # Prioriza a indicação explícita do cadastro do aluno.
    preferencia = getattr(aluno, "responsavel_financeiro", None)
    responsaveis = list(aluno.responsaveis.all())
    if preferencia in ("pai", "mae"):
        escolhido = next((r for r in responsaveis if r.tipo == preferencia), None)
        if escolhido:
            return escolhido
    return next((r for r in responsaveis if r.tipo == "responsavel"), None) or (
        responsaveis[0] if responsaveis else None
    )


def _substituir_paragrafo(paragraph, novo_texto):
    # Mantém o estilo do primeiro run do parágrafo original.
    if paragraph.runs:
        paragraph.runs[0].text = novo_texto
        for run in paragraph.runs[1:]:
            run.text = ""
    else:
        paragraph.add_run(novo_texto)


def _substituir_documento(doc, replacements):
    for paragraph in doc.paragraphs:
        original = paragraph.text
        for antigo, novo in replacements:
            if antigo in original:
                original = original.replace(antigo, str(novo))
        if original != paragraph.text:
            _substituir_paragrafo(paragraph, original)
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                for paragraph in cell.paragraphs:
                    original = paragraph.text
                    for antigo, novo in replacements:
                        if antigo in original:
                            original = original.replace(antigo, str(novo))
                    if original != paragraph.text:
                        _substituir_paragrafo(paragraph, original)


def _valor_extenso_simples(valor):
    # O modelo original exige valor por extenso. Mantém um texto explícito
    # caso o valor não seja coberto pelo conversor local.
    try:
        from num2words import num2words

        reais = int(valor)
        centavos = int(round((valor - Decimal(reais)) * 100))
        texto = num2words(reais, lang="pt_BR") + (" real" if reais == 1 else " reais")
        if centavos:
            texto += (
                " e "
                + num2words(centavos, lang="pt_BR")
                + (" centavo" if centavos == 1 else " centavos")
            )
        return texto.upper()
    except Exception:
        return f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _data_extenso(data):
    return f"{data.day} de {MESES[data.month]} de {data.year}"


def _pais_e_mae(aluno):
    responsaveis = list(aluno.responsaveis.all())
    pai = next((r.nome for r in responsaveis if r.tipo == "pai"), "")
    mae = next((r.nome for r in responsaveis if r.tipo == "mae"), "")
    return pai, mae


def _frequencia(aluno, matricula):
    from home.models import Presenca

    chamadas = Presenca.objects.filter(
        aluno=aluno, chamada__escola=matricula.aluno.escola
    )
    if matricula.ano_letivo_id:
        inicio = getattr(matricula.ano_letivo, "data_inicio", None)
        fim = getattr(matricula.ano_letivo, "data_fim", None)
        if inicio:
            chamadas = chamadas.filter(chamada__data__gte=inicio)
        if fim:
            chamadas = chamadas.filter(chamada__data__lte=fim)
    total = chamadas.count()
    presentes = chamadas.filter(status="P").count()
    return round((presentes / total) * 100) if total else 0


def _gerar_docx(codigo, aluno, escola, responsavel, ano=None):
    modelo = Path(__file__).resolve().parent / "documentos" / CODIGOS[codigo]
    if not modelo.exists():
        raise RuntimeError(f"Modelo DOCX não encontrado: {modelo.name}")
    doc = Document(str(modelo))
    hoje = timezone.localdate()
    pais, mae = _pais_e_mae(aluno)
    nome_resp = (
        responsavel.nome
        if responsavel
        else (mae or pais or "responsável não informado")
    )
    endereco = f"{escola.endereco}, {escola.numero} - {escola.bairro}, {escola.cidade}-{escola.estado}"
    turma = getattr(aluno, "turma", None)
    turma_nome = getattr(turma, "nome", "") if turma else ""
    matricula = (
        Matricula.objects.filter(aluno=aluno)
        .select_related("ano_letivo", "turma")
        .order_by("-ano_letivo__ano")
        .first()
    )
    ano_letivo = matricula.ano_letivo.ano if matricula else hoje.year
    nome_escola_antigo = "Escola Pequeno Aprendiz"
    endereco_antigo = "Avenida Afro Alves de Oliveira N◦ 317- Bairro Novo"
    cidade_antiga = "Camocim de São Félix-PE"
    replacements = [
        (nome_escola_antigo, escola.nome),
        (endereco_antigo, endereco),
        (cidade_antiga, f"{escola.cidade}-{escola.estado}"),
        ("CNPJ: 19.125.858∕0001-00", f"CNPJ: {escola.cnpj}"),
        ("ESCOLA PEQUENO APRENDIZ", escola.nome.upper()),
        ("MARIA SUELI DA LUZ SANTOS", "DIREÇÃO ESCOLAR"),
        ("Matrícula: 203.005 D.O 27.02.14", ""),
        ("Rec. Port: 1308", ""),
        ("LUIZ GUSTAVO DA SILVA SANTANA", aluno.nome.upper()),
        ("LAURA VITÓRIA SILVA FELIX DE MENEZES", aluno.nome.upper()),
        ("MARISA APARECIDA DA SILVA", mae or "não informado"),
        ("LUCIANO PAULO DA SILVA SANTANA", pais or "não informado"),
        ("LUCAS EDINALDO FELIX DE MENEZES", pais or "não informado"),
        ("MARIA DE FATIMA DA SILVA", mae or "não informado"),
        ("UILZA BEZERRA DOS SANTOS", nome_resp.upper()),
        ("LUCICLEIDE MARIA DA SILVVA", nome_resp.upper()),
        ("MARIA SOPHIA EMANUELLY DOS SANTOS", aluno.nome.upper()),
        ("EDGAR CARVALHO DOS SANTOS", aluno.nome.upper()),
        (
            "19 de AGOSTO de 2021",
            (
                _data_extenso(aluno.data_nascimento)
                if aluno.data_nascimento
                else "data de nascimento não informada"
            ),
        ),
        (
            "31 de JANEIRO de 2015",
            (
                _data_extenso(aluno.data_nascimento)
                if aluno.data_nascimento
                else "data de nascimento não informada"
            ),
        ),
        (
            "RECIFE -PE",
            getattr(aluno, "naturalidade", "") or "naturalidade não informada",
        ),
        (
            "INFANTIL III",
            turma_nome or getattr(aluno, "serie_ano", "") or "turma não informada",
        ),
        (
            "Camocim de São Félix, 01 de Dezembro  de 2026",
            f"{escola.cidade}, { _data_extenso(hoje)}",
        ),
        (
            "Camocim de São Félix, 03 de  Julho de 2026",
            f"{escola.cidade}, { _data_extenso(hoje)}",
        ),
        (
            "Camocim de São Félix, 21 de Maio de 2026",
            f"{escola.cidade}, { _data_extenso(hoje)}",
        ),
        (
            "Camocim de São Félix, 28 de Janeiro de 2026",
            f"{escola.cidade}, { _data_extenso(hoje)}",
        ),
    ]

    if codigo == "frequencia_bolsa":
        percentual = _frequencia(aluno, matricula) if matricula else 0
        replacements += [("90%", f"{percentual}%")]
    elif codigo == "transferencia_provisoria":
        serie = (
            getattr(aluno, "serie_ano", "") or turma_nome or "ano escolar não informado"
        )
        replacements += [("4° ANO", serie.upper()), ("5° Ano", "próximo ano letivo")]
    elif codigo in ("quitacao_debitos", "imposto_renda"):
        Mensalidade, Pagamento = _modelos_financeiros()
        pagamentos = Pagamento.objects.filter(
            mensalidade__aluno=aluno,
            mensalidade__escola=escola,
            mensalidade__status="pago",
        )
        if codigo == "imposto_renda":
            ano_ref = int(ano or hoje.year)
            pagamentos = pagamentos.filter(data_pagamento__year=ano_ref)
            total = sum((p.valor for p in pagamentos), Decimal("0.00"))
            replacements += [
                (
                    "R$ 4.800,00",
                    f"R$ {total:,.2f}".replace(",", "X")
                    .replace(".", ",")
                    .replace("X", "."),
                ),
                ("QUATRO MIL E OITOCENTOS REAIS", _valor_extenso_simples(total)),
                ("no ano de 2025", f"no ano de {ano_ref}"),
                ("no ano de 2025", f"no ano de {ano_ref}"),
            ]
        else:
            pagamentos = pagamentos.order_by(
                "mensalidade__ano_referencia", "mensalidade__mes_referencia"
            )
            meses = sorted(
                {
                    (p.mensalidade.ano_referencia, p.mensalidade.mes_referencia)
                    for p in pagamentos
                }
            )
            if meses:
                descricoes = [f"{MESES[m]} de {a}" for a, m in meses]
                periodo = (
                    descricoes[0]
                    if len(descricoes) == 1
                    else f"{descricoes[0]} a {descricoes[-1]}"
                )
            else:
                periodo = "nenhuma parcela paga localizada"
            replacements += [
                (
                    "as parcelas do mês de FEVEREIRO  a Junho e matricula do ano de 2026",
                    f"as parcelas referentes a {periodo}",
                ),
                (
                    "as parcelas do mês de FEVEREIRO a Junho e matricula do ano de 2026",
                    f"as parcelas referentes a {periodo}",
                ),
            ]

    # Atualiza identificação institucional e dados textuais conhecidos do modelo.
    _substituir_documento(doc, replacements)
    outdir = (
        Path(settings.MEDIA_ROOT) / "declaracoes" / str(hoje.year) / f"{hoje.month:02d}"
    )
    outdir.mkdir(parents=True, exist_ok=True)
    filename = f"{codigo}_{aluno.pk}_{timezone.now().strftime('%Y%m%d%H%M%S')}.docx"
    path = outdir / filename
    doc.save(path)
    return path, filename


@login_required
def inicio(request):
    documentos = [
        {
            "codigo": "frequencia_bolsa",
            "titulo": "Declaração de Frequência / Bolsa Menino",
            "descricao": "Comprovação de matrícula e frequência escolar.",
            "icone": "bi-calendar-check",
            "cor": "success",
        },
        {
            "codigo": "quitacao_debitos",
            "titulo": "Declaração de Quitação de Débitos",
            "descricao": "Comprovação de pagamentos realizados à escola.",
            "icone": "bi-patch-check",
            "cor": "primary",
        },
        {
            "codigo": "imposto_renda",
            "titulo": "Declaração de Imposto de Renda",
            "descricao": "Demonstrativo de pagamentos realizados pelo responsável.",
            "icone": "bi-receipt",
            "cor": "info",
        },
        {
            "codigo": "transferencia_provisoria",
            "titulo": "Declaração de Transferência Provisória",
            "descricao": "Comprovação de conclusão e progressão escolar.",
            "icone": "bi-mortarboard",
            "cor": "warning",
        },
    ]
    return render(request, "declaracoes/inicio.html", {"documentos": documentos})


@login_required
def emitir(request, codigo):
    if codigo not in CODIGOS:
        raise Http404("Tipo de declaração inválido.")

    escola = _escola_do_usuario(request.user)

    if not escola:
        messages.error(request, "Seu usuário não possui uma escola vinculada.")
        return redirect("declaracoes:inicio")

    alunos = Aluno.objects.filter(escola=escola).order_by("nome")

    aluno_selecionado = None
    responsaveis = Responsavel.objects.none()
    responsavel_selecionado = None

    if request.method == "POST":
        aluno_id = request.POST.get("aluno")
        responsavel_id = request.POST.get("responsavel")
        ano = request.POST.get("ano_referencia") or None

        aluno_selecionado = get_object_or_404(alunos, pk=aluno_id)

        # Carrega somente os responsáveis deste aluno.
        responsaveis = aluno_selecionado.responsaveis.all().order_by("nome")

        if responsavel_id:
            responsavel_selecionado = responsaveis.filter(pk=responsavel_id).first()

        try:
            path, filename = _gerar_docx(
                codigo, aluno_selecionado, escola, responsavel_selecionado, ano
            )

            emissao = EmissaoDeclaracao(
                escola=escola,
                aluno=aluno_selecionado,
                responsavel=responsavel_selecionado,
                tipo=codigo,
                ano_referencia=int(ano) if ano else None,
                emitido_por=request.user,
            )

            with open(path, "rb") as arquivo:
                emissao.arquivo.save(filename, File(arquivo), save=True)

            return redirect("declaracoes:baixar", pk=emissao.pk)

        except Exception as exc:
            messages.error(request, f"Não foi possível gerar a declaração: {exc}")

    return render(
        request,
        "declaracoes/emitir.html",
        {
            "codigo": codigo,
            "titulo": dict(EmissaoDeclaracao.TIPOS).get(codigo),
            "alunos": alunos,
            "responsaveis": responsaveis,
            "aluno_selecionado": aluno_selecionado,
            "responsavel_selecionado": responsavel_selecionado,
            "ano_atual": timezone.localdate().year,
        },
    )


@login_required
def listar_responsaveis(request, aluno_id):
    from django.http import JsonResponse

    escola = _escola_do_usuario(request.user)

    if not escola:
        return JsonResponse({"responsaveis": []}, status=403)

    aluno = get_object_or_404(Aluno, pk=aluno_id, escola=escola)

    responsaveis = aluno.responsaveis.all().order_by("nome")

    dados = [
        {
            "id": responsavel.pk,
            "nome": responsavel.nome,
        }
        for responsavel in responsaveis
    ]

    return JsonResponse({"responsaveis": dados})


@login_required
def historico(request):
    escola = _escola_do_usuario(request.user)
    emissoes = (
        EmissaoDeclaracao.objects.filter(escola=escola).select_related(
            "aluno", "responsavel", "emitido_por"
        )
        if escola
        else EmissaoDeclaracao.objects.none()
    )
    return render(request, "declaracoes/historico.html", {"emissoes": emissoes})


@login_required
def baixar(request, pk):
    escola = _escola_do_usuario(request.user)
    emissao = get_object_or_404(EmissaoDeclaracao, pk=pk, escola=escola)
    return FileResponse(
        emissao.arquivo.open("rb"),
        as_attachment=True,
        filename=os.path.basename(emissao.arquivo.name),
    )
