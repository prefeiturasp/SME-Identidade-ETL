"""Extração e provisionamento das permissões por perfil SGP."""

from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import pyodbc
import pytest
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.controle_etl.cliente_token_ms import enviar_lote
from apps.controle_etl.models import ExecucaoETL
from apps.controle_etl.tasks import provisionar_permissoes_perfis_sgp
from apps.extracao.services.grupos_e_permissoes import extrair_autorizacao_sgp

PERFIL = "aaaaaaaa-0000-0000-0000-000000000001"
OUTRO = "aaaaaaaa-0000-0000-0000-000000000002"
URL = "/identidade-etl/api/v1/etl/permissoes-perfis-sgp/provisionar/"
FONTE = "apps.extracao.tasks.extrair_autorizacao_sgp"
PROVISIONADOR = (
    "apps.controle_etl.services.autorizacao.ProvisionadorAutorizacao"
)
CARGA = {"sistema": {"id": 1000, "nome": "SGP"}, "perfis": [{"id": PERFIL}]}
DESTINO = "apps.controle_etl.cliente_token_ms.enviar_lote"


def test_extracao_preserva_guid_visao_acoes_e_filhos(settings: Any) -> None:
    """Extrai o grafo de autorização do CoreSSO sem limite de usuários.

    Args:
        settings: Configurações temporárias do Django fornecidas pelo pytest.
    """
    settings.ETL_LOTE_MAXIMO = 1
    coresso = MagicMock()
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
    with patch("config.conexoes_db.conectar_coresso", return_value=coresso):
        dados = extrair_autorizacao_sgp()
    assert dados["perfis"][0]["id"] == PERFIL
    assert not dados["perfis"][1]["ativo"]
    assert dados["acessos"] == [
        {"perfil_id": PERFIL, "modulo_id": 10, "acoes": [1, 2, 4]},
        {"perfil_id": PERFIL, "modulo_id": 11, "acoes": [3]},
    ]
    coresso.close.assert_called_once()


def test_falha_na_leitura_fecha_conexao() -> None:
    """Interrompe a extração quando a consulta ao CoreSSO falha."""
    conexao = MagicMock()
    conexao.cursor.return_value.execute.side_effect = pyodbc.Error("falha")
    with (
        patch("config.conexoes_db.conectar_coresso", return_value=conexao),
        pytest.raises(pyodbc.Error),
    ):
        extrair_autorizacao_sgp()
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
def test_provisionamento_usa_apenas_coresso_e_keycloak() -> None:
    """Provisiona sem consultar APOIO nem publicar no MS-Token."""
    totais = {"perfis": 1, "recursos": 2, "concessoes": 3}
    with (
        patch(FONTE, return_value=CARGA),
        patch("config.conexoes_db.conectar_eol_db_apoio") as conectar_apoio,
        patch(DESTINO) as enviar,
        patch("apps.controle_etl.orquestrador_kc.obter_admin_keycloak"),
        patch(PROVISIONADOR) as provisionador,
    ):
        provisionador.return_value.sincronizar.return_value = totais
        assert provisionar_permissoes_perfis_sgp() == totais
        provisionador.return_value.sincronizar.assert_called_once_with(CARGA)
        provisionador.return_value.definir_estado.assert_called_once_with(
            "pronto"
        )
        conectar_apoio.assert_not_called()
        enviar.assert_not_called()
    execucao = ExecucaoETL.objects.get()
    assert execucao.situacao == ExecucaoETL.Situacao.SUCESSO
    assert execucao.total_extraido == execucao.total_carregado == 1
    assert execucao.disparado_por == "provisionar_permissoes_perfis_sgp"


@pytest.mark.django_db
def test_falha_no_keycloak_nao_marca_provisionamento_pronto() -> None:
    """Registra falha sem liberar o client após erro no provisionamento."""
    with (
        patch(FONTE, return_value=CARGA),
        patch("apps.controle_etl.orquestrador_kc.obter_admin_keycloak"),
        patch(PROVISIONADOR) as provisionador,
        pytest.raises(ValueError),
    ):
        provisionador.return_value.sincronizar.side_effect = ValueError(
            "falha no provisionamento"
        )
        provisionar_permissoes_perfis_sgp()
    provisionador.return_value.definir_estado.assert_not_called()
    execucao = ExecucaoETL.objects.get()
    assert execucao.situacao == ExecucaoETL.Situacao.FALHA
    assert execucao.total_erros == 1 and execucao.total_carregado == 0


@pytest.mark.django_db
def test_falha_na_origem_impede_provisionamento() -> None:
    """Não altera o Keycloak quando a extração do CoreSSO falha."""
    with (
        patch(FONTE, side_effect=pyodbc.Error("falha")),
        patch(PROVISIONADOR) as provisionador,
        pytest.raises(pyodbc.Error),
    ):
        provisionar_permissoes_perfis_sgp()
    provisionador.assert_not_called()
    assert ExecucaoETL.objects.get().situacao == ExecucaoETL.Situacao.FALHA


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
    """Disponibiliza o provisionamento por API e comando Django."""
    settings.API_KEY = "teste"
    cliente = APIClient()
    assert cliente.post(URL).status_code == 401
    assert (
        cliente.post(
            URL.replace("/provisionar/", "/sincronizar/"),
            HTTP_X_API_KEY="teste",
        ).status_code
        == 404
    )
    with patch(
        "apps.controle_etl.tasks.provisionar_permissoes_perfis_sgp",
        return_value={"processados": 2},
    ):
        resposta = cliente.post(URL, HTTP_X_API_KEY="teste")
    assert resposta.status_code == 200
    assert resposta.json() == {"processados": 2}
    with patch(
        "apps.controle_etl.management.commands.provisionar_permissoes_perfis_sgp.provisionar_permissoes_perfis_sgp",
        return_value={"processados": 2},
    ) as sincronizar:
        call_command("provisionar_permissoes_perfis_sgp")
    sincronizar.assert_called_once_with()


@pytest.mark.parametrize(
    "erro",
    [
        pyodbc.Error("origem"),
        httpx.ConnectError("destino"),
        ValueError("resposta"),
    ],
)
def test_endpoint_oculta_falhas(settings: Any, erro: Exception) -> None:
    """Retorna 502 sem expor a conexão ou interpretar falha como vazio."""
    settings.API_KEY = "teste"
    with patch(
        "apps.controle_etl.tasks.provisionar_permissoes_perfis_sgp",
        side_effect=erro,
    ):
        resposta = APIClient().post(URL, HTTP_X_API_KEY="teste")
    assert resposta.status_code == 502
    assert resposta.json() == {
        "detalhe": "Falha ao provisionar permissões dos perfis SGP."
    }
