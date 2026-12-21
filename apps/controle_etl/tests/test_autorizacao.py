"""Provisionamento nativo, idempotencia e revogacao de concessoes."""

from copy import deepcopy
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from apps.controle_etl.orquestrador_kc import provisionar_client_kc
from apps.controle_etl.services.autorizacao import ProvisionadorAutorizacao
from apps.staging.models import PerfilCoressoStaging, SistemaStaging

PERFIL = "aaaaaaaa-0000-0000-0000-000000000001"
CARGA = {
    "perfis": [{"id": PERFIL, "nome": "Gestor", "ativo": True, "visao": 1}],
    "modulos": [{"id": 10, "nome": "Modulo", "pai": None}],
    "acessos": [{"perfil_id": PERFIL, "modulo_id": 10, "acoes": [1, 4]}],
}


@pytest.fixture
def admin() -> Any:
    """Simula a persistencia das representacoes da Admin API."""
    sdk = MagicMock()
    client = {
        "id": "client",
        "clientId": "sgp-test",
        "authorizationServicesEnabled": False,
        "attributes": {"coresso_sis_id": "1000", "preservar": "sim"},
    }
    sdk.get_clients.side_effect = lambda: [deepcopy(client)]
    sdk.get_client.side_effect = lambda _: deepcopy(client)
    sdk.update_client.side_effect = lambda _, dados: client.update(
        deepcopy(dados)
    )
    sdk.connection.realm_name = "teste"
    colecoes: dict[str, dict[str, Any]] = {
        chave: {}
        for chave in [
            "scopes",
            "resources",
            "policies",
            "permissions",
            "roles",
        ]
    }

    def criar(tipo: str, dados: dict[str, Any]) -> Any:
        """Armazena um objeto e gera um identificador estavel."""
        objeto = deepcopy(dados)
        identificador = dados["name"]
        objeto["_id" if tipo == "resources" else "id"] = identificador
        colecoes[tipo][identificador] = objeto
        return deepcopy(objeto)

    for tipo in ["scopes", "resources", "policies", "permissions"]:
        getattr(sdk, f"get_client_authz_{tipo}").side_effect = (
            lambda _, tipo=tipo: deepcopy(list(colecoes[tipo].values()))
        )
    sdk.get_client_roles.side_effect = lambda *a, **k: deepcopy(
        list(colecoes["roles"].values())
    )
    sdk.get_client_role.side_effect = lambda _, nome: deepcopy(
        colecoes["roles"][nome]
    )
    sdk.create_client_role.side_effect = lambda _, dados: criar("roles", dados)
    sdk.update_client_role.side_effect = lambda _, nome, dados: colecoes[
        "roles"
    ][nome].update(deepcopy(dados))
    sdk.create_client_authz_scopes.side_effect = lambda _, dados: criar(
        "scopes", dados
    )
    sdk.create_client_authz_resource.side_effect = lambda _, dados: criar(
        "resources", dados
    )
    sdk.create_client_authz_role_based_policy.side_effect = (
        lambda _, dados: criar("policies", dados)
    )
    sdk.create_client_authz_scope_permission.side_effect = (
        lambda dados, _: criar("permissions", dados)
    )

    def alterar(url: str, data: str) -> Any:
        """Atualiza um objeto sem trocar seu identificador."""
        import json

        caminho = url.split("/resource-server/")[1]
        tipo, identificador = caminho.rsplit("/", 1)
        colecao = {
            "resource": "resources",
            "policy/role": "policies",
            "permission/scope": "permissions",
        }[tipo]
        colecoes[colecao][identificador].update(json.loads(data))
        resposta = MagicMock()
        resposta.status_code = 204
        return resposta

    def remover_politica(_: str, identificador: str) -> None:
        """Remove policies ou permissions pelo identificador."""
        colecoes["policies"].pop(identificador, None)
        colecoes["permissions"].pop(identificador, None)

    sdk.connection.raw_put.side_effect = alterar
    sdk.delete_client_authz_policy.side_effect = remover_politica
    sdk.delete_client_authz_resource.side_effect = (
        lambda _, identificador: colecoes["resources"].pop(identificador)
    )
    sdk.colecoes = colecoes
    sdk.representacao = client
    return sdk


@pytest.mark.django_db
def test_cria_atualiza_e_revoga_sem_remover_objetos_externos(
    admin: Any,
) -> None:
    """Segunda carga mantem IDs e remove somente concessoes administradas."""
    sistema = SistemaStaging.objects.create(coresso_sis_id=1000, nome="SGP")
    service = ProvisionadorAutorizacao(admin, sistema)
    assert service.sincronizar(deepcopy(CARGA)) == {
        "perfis": 1,
        "recursos": 1,
        "concessoes": 1,
    }
    assert (
        admin.representacao["attributes"]["identidade.authz.status"]
        == "carregando"
    )
    versao = admin.representacao["attributes"]["identidade.authz.versao"]
    service.definir_estado("pronto")
    assert admin.representacao["attributes"]["preservar"] == "sim"
    assert PerfilCoressoStaging.objects.get().kc_role_id == "Gestor"
    assert service.sincronizar(deepcopy(CARGA))["concessoes"] == 1
    assert (
        admin.representacao["attributes"]["identidade.authz.versao"] != versao
    )
    assert len(admin.colecoes["roles"]) == 1
    assert len(admin.colecoes["scopes"]) == 4
    admin.colecoes["permissions"]["externa"] = {
        "id": "externa",
        "name": "externa",
    }
    admin.colecoes["policies"]["externa"] = {
        "id": "externa",
        "name": "externa",
    }
    admin.colecoes["resources"]["externo"] = {
        "_id": "externo",
        "name": "externo",
    }
    assert service.sincronizar(
        {"perfis": [], "modulos": [], "acessos": []}
    ) == {"perfis": 0, "recursos": 0, "concessoes": 0}
    assert list(admin.colecoes["permissions"]) == ["externa"]
    assert list(admin.colecoes["policies"]) == ["externa"]
    assert list(admin.colecoes["resources"]) == ["externo"]
    assert list(admin.colecoes["roles"]) == ["Gestor"]


@pytest.mark.django_db
def test_client_novo_e_padrao_inicial(admin: Any) -> None:
    """Cria um client se necessario e retira apenas o padrao gerado."""
    sistema = SistemaStaging.objects.create(coresso_sis_id=1000, nome="SGP")
    admin.get_clients.return_value = []
    admin.get_clients.side_effect = None
    admin.colecoes["permissions"]["default"] = {
        "id": "default",
        "name": "Default Permission",
    }
    admin.colecoes["policies"]["default"] = {
        "id": "default",
        "name": "Default Policy",
    }
    admin.colecoes["resources"]["default"] = {
        "_id": "default",
        "name": "Default Resource",
    }
    with patch(
        "apps.controle_etl.services.autorizacao.provisionar_client_kc",
        return_value={"kc_uuid": "client"},
    ) as provisionar:
        ProvisionadorAutorizacao(admin, sistema).sincronizar(deepcopy(CARGA))
    provisionar.assert_called_once_with(admin, sistema)
    assert "default" not in admin.colecoes["permissions"]
    assert "default" not in admin.colecoes["policies"]
    assert "default" not in admin.colecoes["resources"]


@pytest.mark.django_db
def test_inativo_metadados_e_modulo_filho(admin: Any) -> None:
    """Preserva GUID preexistente e marca filhos sem conceder ao inativo."""
    sistema = SistemaStaging.objects.create(coresso_sis_id=1000, nome="SGP")
    PerfilCoressoStaging.objects.create(
        coresso_gru_id=PERFIL.upper(), coresso_sis_id=1000, nome="Gestor"
    )
    carga = deepcopy(CARGA)
    carga["perfis"][0]["ativo"] = False
    carga["modulos"][0]["pai"] = 99
    carga["acessos"] = []
    ProvisionadorAutorizacao(admin, sistema).sincronizar(carga)
    assert PerfilCoressoStaging.objects.count() == 1
    assert PerfilCoressoStaging.objects.get().situacao == 2
    assert admin.colecoes["roles"]["Gestor"]["attributes"][
        "identidade.ativo"
    ] == ["false"]
    assert list(admin.colecoes["resources"].values())[0]["attributes"][
        "modulo_raiz"
    ] == ["false"]


@pytest.mark.django_db
def test_ambiguidades_nao_sobrescrevem_roles(admin: Any) -> None:
    """Falha em vez de vincular um perfil a uma role de outra origem."""
    sistema = SistemaStaging.objects.create(coresso_sis_id=1000, nome="SGP")
    service = ProvisionadorAutorizacao(admin, sistema)
    admin.get_clients.side_effect = None
    admin.get_clients.return_value = [admin.representacao, admin.representacao]
    with pytest.raises(ValueError, match="clients"):
        service.sincronizar(deepcopy(CARGA))
    service.client_id = "client"
    perfil = CARGA["perfis"][0]
    with pytest.raises(ValueError, match="roles"):
        service._role(
            perfil, [{"attributes": {"coresso_gru_id": [PERFIL]}}] * 2
        )
    with pytest.raises(ValueError, match="outro perfil"):
        service._role(perfil, [{"name": "Gestor", "attributes": {}}])
    admin.create_client_role.assert_not_called()


@pytest.mark.django_db
def test_provisionamento_antigo_preserva_autorizacao(admin: Any) -> None:
    """Uma carga de sistemas existente nao desabilita a autorizacao nova."""
    sistema = SistemaStaging.objects.create(
        coresso_sis_id=1000, nome="SGP", sigla="sgp"
    )
    admin.representacao["authorizationServicesEnabled"] = True
    admin.representacao["attributes"]["identidade.authz.status"] = "pronto"
    admin.get_client_id.return_value = "client"
    provisionar_client_kc(admin, sistema)
    assert admin.representacao["authorizationServicesEnabled"] is True
    assert admin.representacao["serviceAccountsEnabled"] is True
    assert (
        admin.representacao["attributes"]["identidade.authz.status"]
        == "pronto"
    )
