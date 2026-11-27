"""Extração, contrato de lote e auditoria das permissões por perfil SGP."""

from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import psycopg2
import pyodbc
import pytest
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.controle_etl.cliente_token_ms import enviar_lote
from apps.controle_etl.models import ExecucaoETL, RastreioTentativa
from apps.controle_etl.tasks import sincronizar_permissoes_perfis_sgp
from apps.extracao.services.grupos_e_permissoes import (
    extrair_autorizacao_sgp,
    extrair_codigos_permissoes_sgp,
)

PERFIL = "aaaaaaaa-0000-0000-0000-000000000001"
OUTRO = "aaaaaaaa-0000-0000-0000-000000000002"
URL = "/identidade-etl/api/v1/etl/permissoes-perfis-sgp/sincronizar/"
FONTE = "apps.extracao.tasks.extrair_autorizacao_sgp"
CATALOGO = "apps.extracao.tasks.extrair_codigos_permissoes_sgp"
PROVISIONADOR = (
    "apps.controle_etl.services.autorizacao.ProvisionadorAutorizacao"
)
CARGA = {"sistema": {"id": 1000, "nome": "SGP"}, "perfis": [{"id": PERFIL}]}
DESTINO = "apps.controle_etl.cliente_token_ms.enviar_lote"


def test_extracao_preserva_guid_visao_acoes_e_filhos(settings: Any) -> None:
    """Extrai grafo completo sem limite de usuarios ou codigos do apoio."""
    settings.ETL_LOTE_MAXIMO = 1
    coresso, apoio = MagicMock(), MagicMock()
    coresso.cursor.return_value.fetchall.side_effect = [
        [(1000, "SGP")],
        [(PERFIL.upper(), "Gestor", 1, 1), (OUTRO, "Inativo", 2, 2)],
        [(10, "Raiz", None), (11, "Filho", 10)],
        [
            (PERFIL, 10, True, False, False, True),
            (PERFIL, 10, False, True, False, False),
            (PERFIL, 11, False, False, True, False),
            (PERFIL, 11, False, False, False, False),
        ],
    ]
    apoio.cursor.return_value.__enter__.return_value.fetchall.return_value = [
        (101, 10, 1),
        (999, None, 1),
    ]
    with patch("config.conexoes_db.conectar_coresso", return_value=coresso):
        dados = extrair_autorizacao_sgp()
    assert dados["perfis"][0]["id"] == PERFIL
    assert not dados["perfis"][1]["ativo"]
    assert dados["acessos"] == [
        {"perfil_id": PERFIL, "modulo_id": 10, "acoes": [1, 2, 4]},
        {"perfil_id": PERFIL, "modulo_id": 11, "acoes": [3]},
    ]
    with patch("config.conexoes_db.conectar_eol_db_apoio", return_value=apoio):
        assert extrair_codigos_permissoes_sgp() == [
            {"codigo": 101, "modulo_id": 10, "acao": 1}
        ]
    coresso.close.assert_called_once()
    apoio.close.assert_called_once()
    apoio.set_session.assert_called_once_with(readonly=True)


def test_falha_na_leitura_fecha_conexoes() -> None:
    """Interrompe a extracao em vez de interpretar falha como revogacao."""
    for origem, extrair, erro in [
        ("coresso", extrair_autorizacao_sgp, pyodbc.Error("falha")),
        (
            "eol_db_apoio",
            extrair_codigos_permissoes_sgp,
            psycopg2.Error("falha"),
        ),
    ]:
        conexao = MagicMock()
        conexao.cursor.return_value.execute.side_effect = erro
        cursor = conexao.cursor.return_value.__enter__.return_value
        cursor.execute.side_effect = erro
        with (
            patch(
                f"config.conexoes_db.conectar_{origem}", return_value=conexao
            ),
            pytest.raises(type(erro)),
        ):
            extrair()
        conexao.close.assert_called_once()


def test_origem_inconsistente_rejeitada() -> None:
    """Rejeita sistema ausente e concessao sem perfil ativo conhecido."""
    for respostas in [
        [[]],
        [
            [(1000, "SGP")],
            [],
            [(10, "Raiz", None)],
            [(PERFIL, 10, True, False, False, False)],
        ],
    ]:
        conexao = MagicMock()
        conexao.cursor.return_value.fetchall.side_effect = respostas
        with (
            patch("config.conexoes_db.conectar_coresso", return_value=conexao),
            pytest.raises(ValueError),
        ):
            extrair_autorizacao_sgp()
        conexao.close.assert_called_once()


@pytest.mark.django_db
def test_sincronizacao_publica_secao_e_registra_totais(settings: Any) -> None:
    """Exige confirmação do destino e reutiliza a autenticação do lote."""
    settings.TOKEN_MS_API_KEY = "chave-teste"
    registros = [{"codigo": 101, "modulo_id": 10, "acao": 1}]
    with (
        patch(FONTE, return_value=CARGA),
        patch(CATALOGO, return_value=registros),
        patch("apps.controle_etl.orquestrador_kc.obter_admin_keycloak"),
        patch(PROVISIONADOR) as provisionador,
        patch("httpx.Client.post") as post,
    ):
        post.return_value = httpx.Response(
            200,
            json={"codigos_permissoes_sgp": {"processados": 1}},
            request=httpx.Request("POST", "http://token/"),
        )
        provisionador.return_value.sincronizar.return_value = {"perfis": 1}
        assert sincronizar_permissoes_perfis_sgp() == {
            "perfis": 1,
            "catalogo": {"processados": 1},
        }
        provisionador.return_value.definir_estado.assert_called_once_with(
            "pronto"
        )
        corpo = post.call_args.kwargs["json"]
        assert corpo["usuarios"] == []
        assert corpo["codigos_permissoes_sgp"] == registros
        assert "sistemas_recuperacao_senha" not in corpo
        assert post.call_args.kwargs["headers"]["X-API-Key"] == "chave-teste"
    execucao = ExecucaoETL.objects.get()
    assert str(execucao.id_execucao) == corpo["id_execucao"]
    assert execucao.situacao == ExecucaoETL.Situacao.SUCESSO
    assert execucao.total_extraido == execucao.total_carregado == 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    "resposta", [{}, {"processados": 0}, {"processados": True}]
)
def test_confirmacao_ausente_ou_incompleta_falha(resposta: dict) -> None:
    """Não registra sucesso quando o destino ignora ou trunca a seção."""
    with (
        patch(FONTE, return_value=CARGA),
        patch(CATALOGO, return_value=[{"codigo": 101}]),
        patch("apps.controle_etl.orquestrador_kc.obter_admin_keycloak"),
        patch(PROVISIONADOR) as provisionador,
        patch(DESTINO, return_value={"codigos_permissoes_sgp": resposta}),
        pytest.raises(ValueError),
    ):
        sincronizar_permissoes_perfis_sgp()
    provisionador.return_value.definir_estado.assert_not_called()
    execucao = ExecucaoETL.objects.get()
    assert execucao.situacao == ExecucaoETL.Situacao.FALHA
    assert execucao.total_erros == 1 and execucao.total_carregado == 0


@pytest.mark.django_db
def test_falha_na_origem_nao_publica_lista_vazia() -> None:
    """Preserva a carga anterior quando uma das fontes está indisponível."""
    with (
        patch(FONTE, side_effect=pyodbc.Error("falha")),
        patch(DESTINO) as enviar,
        pytest.raises(pyodbc.Error),
    ):
        sincronizar_permissoes_perfis_sgp()
    enviar.assert_not_called()
    assert ExecucaoETL.objects.get().situacao == ExecucaoETL.Situacao.FALHA


@pytest.mark.django_db
@pytest.mark.parametrize(
    "etapa",
    [
        "extrair_autorizacao_coresso",
        "extrair_catalogo_db_apoio",
        "provisionar_autorizacao_keycloak",
        "enviar_catalogo_token_ms",
        "finalizar_autorizacao_keycloak",
    ],
)
def test_falha_registra_etapa_traceback_sem_credenciais(
    settings: Any, etapa: str
) -> None:
    """Correlaciona a falha persistida ao log sem divulgar credenciais."""
    settings.KEYCLOAK_SENHA_ADMIN = "senha-sigilosa-teste"
    settings.TOKEN_MS_API_KEY = "chave-sigilosa-teste"
    erro = ValueError(
        "Falha administrativa: senha-sigilosa-teste chave-sigilosa-teste "
        "postgres://usuario:segredo@banco/exemplo"
    )
    with (
        patch(FONTE, return_value=CARGA) as fonte,
        patch(CATALOGO, return_value=[{"codigo": 101}]) as catalogo,
        patch("apps.controle_etl.orquestrador_kc.obter_admin_keycloak"),
        patch(PROVISIONADOR) as provisionador,
        patch(
            DESTINO,
            return_value={"codigos_permissoes_sgp": {"processados": 1}},
        ) as destino,
        patch("apps.controle_etl.tasks.logger.error") as log,
    ):
        alvos = {
            "extrair_autorizacao_coresso": fonte,
            "extrair_catalogo_db_apoio": catalogo,
            "provisionar_autorizacao_keycloak": (
                provisionador.return_value.sincronizar
            ),
            "enviar_catalogo_token_ms": destino,
            "finalizar_autorizacao_keycloak": (
                provisionador.return_value.definir_estado
            ),
        }
        alvos[etapa].side_effect = erro
        with pytest.raises(ValueError) as capturado:
            sincronizar_permissoes_perfis_sgp()
    assert capturado.value is erro
    execucao = ExecucaoETL.objects.get()
    tentativa = RastreioTentativa.objects.get(id_execucao=execucao.id_execucao)
    assert tentativa.numero_tentativa == 1
    assert tentativa.duracao_segundos >= 0
    assert f"etapa={etapa}" in tentativa.erro
    assert "Traceback" in tentativa.erro
    assert "ValueError: Falha administrativa" in tentativa.erro
    for segredo in ("senha-sigilosa-teste", "chave-sigilosa-teste", "segredo"):
        assert segredo not in tentativa.erro
    log.assert_called_once()
    assert log.call_args.args[1] == execucao.id_execucao
    assert log.call_args.args[2] == tentativa.erro


def test_cliente_antigo_nao_envia_secao_nova() -> None:
    """Preserva o corpo dos lotes enviados pelos fluxos existentes."""
    with patch("httpx.Client.post") as post:
        post.return_value = httpx.Response(
            200, json={}, request=httpx.Request("POST", "http://token/")
        )
        enviar_lote([], id_execucao="execucao")
    assert post.call_args.kwargs["json"] == {
        "usuarios": [],
        "id_execucao": "execucao",
    }


def test_comando_e_endpoint(settings: Any) -> None:
    """Disponibiliza a mesma sincronização por API e comando Django."""
    settings.API_KEY = "teste"
    cliente = APIClient()
    assert cliente.post(URL).status_code == 401
    with patch(
        "apps.controle_etl.tasks.sincronizar_permissoes_perfis_sgp",
        return_value={"processados": 2},
    ):
        resposta = cliente.post(URL, HTTP_X_API_KEY="teste")
    assert resposta.status_code == 200
    assert resposta.json() == {"processados": 2}
    with patch(
        "apps.controle_etl.management.commands.sincronizar_permissoes_perfis_sgp.sincronizar_permissoes_perfis_sgp",
        return_value={"processados": 2},
    ) as sincronizar:
        call_command("sincronizar_permissoes_perfis_sgp")
    sincronizar.assert_called_once_with()


@pytest.mark.parametrize(
    "erro",
    [
        pyodbc.Error("origem"),
        psycopg2.Error("apoio"),
        httpx.ConnectError("destino"),
        ValueError("resposta"),
    ],
)
def test_endpoint_oculta_falhas(settings: Any, erro: Exception) -> None:
    """Retorna 502 sem expor a conexão ou interpretar falha como vazio."""
    settings.API_KEY = "teste"
    with patch(
        "apps.controle_etl.tasks.sincronizar_permissoes_perfis_sgp",
        side_effect=erro,
    ):
        resposta = APIClient().post(URL, HTTP_X_API_KEY="teste")
    assert resposta.status_code == 502
    assert resposta.json() == {
        "detalhe": "Falha ao sincronizar permissões dos perfis SGP."
    }
