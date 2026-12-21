"""Extração consistente e confirmação integral dos catálogos de APOIO."""

import sqlite3
from copy import deepcopy
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import UUID

import httpx
import psycopg2
import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from rest_framework.test import APIClient

from apps.controle_etl.models import ExecucaoETL, RastreioTentativa
from apps.controle_etl.services.autorizacao_sgp import (
    sincronizar_autorizacao_sgp,
)
from apps.extracao.services.autorizacao_sgp import extrair_autorizacao_sgp
from apps.extracao.sql import autorizacao_sgp_queries as queries

SERVICO = "apps.controle_etl.services.autorizacao_sgp."
GUID = UUID("aaaaaaaa-0000-0000-0000-000000000001")


def carga() -> dict[str, Any]:
    """Monta o snapshot esperado sem IDs internos do MS-Token.

    Returns:
        Catálogos de códigos, mapeamentos e parâmetros usados nos testes.
    """
    return {
        "codigos_permissoes_sgp": [
            {"codigo": 10, "modulo_id": None, "acao": 1}
        ],
        "grupos_sgp": [
            {
                "id": 1,
                "guid_perfil": str(GUID),
                "nome": "Professor",
                "abrangencia_codigo": 2,
                "perfil_manual": False,
            }
        ],
        "grupos_cargos_sgp": [{"grupo": 1, "cargo_codigo": 3379}],
        "grupos_funcoes_atividade_sgp": [
            {"id": 50, "grupo": 1, "funcao_atividade_codigo": None}
        ],
        "grupos_funcoes_externas_sgp": [
            {"grupo": 1, "funcao_externa_codigo": 3}
        ],
        "grupos_permissoes_sgp": [{"grupo": 1, "permissao_codigo": 10}],
        "parametros_sgp": [
            {"nome": "codigos_componentes_cj", "valor": " 514,526 "},
            {"nome": "parametro_adicional", "valor": "valor livre"},
            {"nome": "parametro_nulo", "valor": None},
            {"nome": "parametro_vazio", "valor": ""},
        ],
    }


def confirmacao(dados: dict) -> dict:
    """Monta os totais confirmados por todas as seções.

    Args:
        dados: Snapshot enviado.

    Returns:
        Totais no formato do MS-Token.
    """
    return {
        secao: {"processados": len(registros)}
        for secao, registros in dados.items()
    }


def test_extracao_consistente_sem_limite_de_usuarios(settings: Any) -> None:
    """Extrai o grafo inteiro numa sessão somente leitura consistente.

    Args:
        settings: Configurações temporárias do Django fornecidas pelo pytest.
    """
    settings.ETL_LOTE_MAXIMO = 1
    dados = carga()
    conexao = MagicMock()
    cursor = conexao.cursor.return_value.__enter__.return_value
    resultados = {}
    for secao, sql in (
        ("grupos_sgp", queries.GRUPOS),
        ("grupos_cargos_sgp", queries.CARGOS),
        ("grupos_funcoes_atividade_sgp", queries.FUNCOES_ATIVIDADE),
        ("grupos_funcoes_externas_sgp", queries.FUNCOES_EXTERNAS),
        ("grupos_permissoes_sgp", queries.PERMISSOES),
    ):
        registros = deepcopy(dados[secao])
        if secao == "grupos_sgp":
            registros[0]["guid_perfil"] = GUID
        resultados[sql] = (
            [(campo,) for campo in registros[0]],
            [tuple(item.values()) for item in registros],
        )
    resultados[queries.CODIGOS_PERMISSOES_SGP] = (
        [("codigo",), ("modulo_id",), ("acao",)],
        [(10, None, 1)],
    )
    resultados[queries.PARAMETROS] = (
        [],
        [(item["nome"], item["valor"]) for item in dados["parametros_sgp"]],
    )

    def executar(sql: str, *params: Any) -> None:
        """Configura as linhas de cada consulta simulada.

        Args:
            sql: Consulta cujo resultado será disponibilizado pelo cursor.
            params: Parâmetros enviados para a consulta simulada.
        """
        cursor.description, linhas = resultados[sql]
        cursor.fetchall.return_value = linhas

    cursor.execute.side_effect = executar
    with patch(
        "config.conexoes_db.conectar_eol_db_apoio", return_value=conexao
    ) as conectar:
        assert extrair_autorizacao_sgp() == dados
    conectar.assert_called_once_with()
    conexao.cursor.assert_called_once_with()
    conexao.set_session.assert_called_once_with(
        readonly=True, isolation_level="REPEATABLE READ"
    )
    conexao.close.assert_called_once()
    assert cursor.execute.call_count == 7
    assert cursor.execute.call_args.args == (queries.PARAMETROS,)


def test_consulta_parametros_exclui_apenas_token_limpa_cache() -> None:
    """Filtra o token operacional sem restringir os demais parâmetros."""
    registros = [
        ("tokenLimpaCache", "token-descartado"),
        ("tokenLimpaCacheAdicional", "preservado"),
        ("parametro_novo", "  valor livre  "),
        ("parametro_nulo", None),
        ("parametro_vazio", ""),
    ]
    conexao = sqlite3.connect(":memory:")
    try:
        conexao.execute("ATTACH DATABASE ':memory:' AS public")
        conexao.execute(
            "CREATE TABLE public.parametros (nome TEXT, valor TEXT)"
        )
        conexao.executemany(
            "INSERT INTO public.parametros (nome, valor) VALUES (?, ?)",
            registros,
        )
        resultado = conexao.execute(queries.PARAMETROS).fetchall()
    finally:
        conexao.close()
    assert resultado == sorted(registros[1:])


def test_falha_de_extracao_fecha_conexao_e_nao_retorna_parcial() -> None:
    """Não transforma falha de consulta em carga vazia."""
    conexao = MagicMock()
    cursor = conexao.cursor.return_value.__enter__.return_value
    cursor.execute.side_effect = RuntimeError("falha")
    with (
        patch(
            "config.conexoes_db.conectar_eol_db_apoio", return_value=conexao
        ),
        pytest.raises(RuntimeError),
    ):
        extrair_autorizacao_sgp()
    conexao.close.assert_called_once()


@pytest.mark.django_db
def test_envio_com_retry_e_totais_confirmados(settings: Any) -> None:
    """Publica o mesmo grafo completo mesmo após falha transitória.

    Args:
        settings: Configurações temporárias do Django fornecidas pelo pytest.
    """
    settings.TOKEN_MS_URL = "http://token/identidade-token"
    settings.TOKEN_MS_API_KEY = "teste"
    settings.TOKEN_MS_API_KEY_HEADER = "X-API-Key"
    dados = carga()
    resposta = confirmacao(dados)
    request = httpx.Request(
        "POST", "http://token/api/v1/autorizacao-sgp/push-batch/"
    )
    with (
        patch(SERVICO + "extrair_autorizacao_sgp", return_value=dados),
        patch("apps.controle_etl.cliente_token_ms.httpx.Client") as cliente,
        patch("apps.controle_etl.cliente_token_ms._aguardar_nova_tentativa"),
    ):
        post = cliente.return_value.__enter__.return_value.post
        post.side_effect = [
            httpx.Response(503, request=request),
            httpx.Response(200, json=resposta, request=request),
        ]
        assert sincronizar_autorizacao_sgp() == resposta
        assert post.call_count == 2
        primeiro, segundo = post.call_args_list
        assert primeiro.kwargs["json"] == segundo.kwargs["json"]
        assert segundo.kwargs["json"] == {
            "id_execucao": segundo.kwargs["json"]["id_execucao"],
            **dados,
        }
        assert "autorizacao_sgp" not in segundo.kwargs["json"]
        assert "usuarios" not in segundo.kwargs["json"]
        assert segundo.args[0] == (
            "http://token/identidade-token/api/v1/autorizacao-sgp/push-batch/"
        )
        assert segundo.kwargs["headers"]["X-API-Key"] == "teste"
    execucao = ExecucaoETL.objects.get()
    assert execucao.total_extraido == execucao.total_carregado == 10
    assert execucao.situacao == ExecucaoETL.Situacao.SUCESSO


@pytest.mark.django_db
@pytest.mark.parametrize(
    "caso",
    [
        "sem_grupos",
        "sem_parametros",
        "sem_codigos",
        "quantidade_errada",
        "booleano",
        "sem_cargos",
    ],
)
def test_confirmacao_incompleta_nao_registra_sucesso(caso: str) -> None:
    """Exige contagem inteira exata de todos os conjuntos enviados.

    Args:
        caso: Tipo de confirmação inválida parametrizado pelo pytest.
    """
    dados = carga()
    resposta = confirmacao(dados)
    if caso.startswith("sem_"):
        secao = {
            "sem_grupos": "grupos_sgp",
            "sem_parametros": "parametros_sgp",
            "sem_codigos": "codigos_permissoes_sgp",
        }.get(caso)
        if secao:
            del resposta[secao]
        else:
            del resposta["grupos_cargos_sgp"]
    else:
        resposta["parametros_sgp"]["processados"] = (
            True if caso == "booleano" else 0
        )
    with (
        patch(SERVICO + "extrair_autorizacao_sgp", return_value=dados),
        patch(SERVICO + "enviar_autorizacao_sgp", return_value=resposta),
        pytest.raises(ValueError, match="confirmou"),
    ):
        sincronizar_autorizacao_sgp()
    execucao = ExecucaoETL.objects.get()
    assert execucao.situacao == ExecucaoETL.Situacao.FALHA
    assert execucao.total_carregado == 0
    assert execucao.total_extraido == 10
    assert "validar_confirmacao" in RastreioTentativa.objects.get().erro


@pytest.mark.django_db
def test_falha_na_origem_nao_publica_e_nao_expoe_credenciais() -> None:
    """Registra a etapa de falha sem persistir texto do driver."""
    with (
        patch(
            SERVICO + "extrair_autorizacao_sgp",
            side_effect=RuntimeError("password=segredo"),
        ),
        patch(SERVICO + "enviar_autorizacao_sgp") as publicar,
        pytest.raises(RuntimeError),
    ):
        sincronizar_autorizacao_sgp()
    publicar.assert_not_called()
    assert ExecucaoETL.objects.get().situacao == ExecucaoETL.Situacao.FALHA
    assert "segredo" not in RastreioTentativa.objects.get().erro


def test_comando_publica_sem_receber_arquivo() -> None:
    """O comando usa a extração do serviço e confirma seus totais."""
    alvo = (
        "apps.controle_etl.management.commands."
        "sincronizar_autorizacao_sgp.sincronizar_autorizacao_sgp"
    )
    with patch(alvo, return_value={}) as sincronizar:
        call_command("sincronizar_autorizacao_sgp")
    sincronizar.assert_called_once_with()
    with (
        patch(alvo, side_effect=RuntimeError("password=segredo")),
        pytest.raises(CommandError, match="Consulte"),
    ):
        call_command("sincronizar_autorizacao_sgp")


def test_endpoint_sincroniza_todas_tabelas_e_exige_autenticacao(
    settings: Any,
) -> None:
    """Dispara uma carga completa e retorna a confirmação por tabela.

    Args:
        settings: Configurações temporárias do Django fornecidas pelo pytest.
    """
    settings.API_KEY = "teste"
    url = "/identidade-etl/api/v1/etl/autorizacao-sgp/sincronizar/"
    cliente = APIClient()
    esperado = confirmacao(carga())
    with patch(
        "apps.controle_etl.services.autorizacao_sgp.sincronizar_autorizacao_sgp",
        return_value=esperado,
    ) as sincronizar:
        assert cliente.post(url).status_code == 401
        sincronizar.assert_not_called()
        assert cliente.get(url, HTTP_X_API_KEY="teste").status_code == 405
        sincronizar.assert_not_called()
        resposta = cliente.post(url, HTTP_X_API_KEY="teste")
    assert resposta.status_code == 200
    assert resposta.json() == esperado
    sincronizar.assert_called_once_with()


@pytest.mark.parametrize(
    "erro",
    [
        psycopg2.Error("password=segredo"),
        httpx.ConnectError("password=segredo"),
        ValueError("password=segredo"),
    ],
)
def test_endpoint_sincronizacao_oculta_falhas(
    settings: Any,
    erro: Exception,
) -> None:
    """Retorna erro sem expor detalhes da conexão ou do destino.

    Args:
        settings: Configurações temporárias do Django fornecidas pelo pytest.
        erro: Falha simulada na origem, publicação ou confirmação.
    """
    settings.API_KEY = "teste"
    with patch(
        "apps.controle_etl.services.autorizacao_sgp.sincronizar_autorizacao_sgp",
        side_effect=erro,
    ):
        resposta = APIClient().post(
            "/identidade-etl/api/v1/etl/autorizacao-sgp/sincronizar/",
            HTTP_X_API_KEY="teste",
        )
    assert resposta.status_code == 502
    assert resposta.json() == {
        "detalhe": "Falha ao sincronizar autorização SGP."
    }
