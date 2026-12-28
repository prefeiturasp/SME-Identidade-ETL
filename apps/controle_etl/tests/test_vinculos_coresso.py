"""Regressão da resolução dos UUIDs de grupo em vínculos CoreSSO."""

from unittest.mock import MagicMock, patch

import pytest
from django.test import override_settings
from rest_framework.test import APIClient

from apps.controle_etl.orquestrador_kc import (
    _atribuir_roles_sistema,
    atribuir_client_roles_usuario_kc,
)
from apps.extracao.services.grupos_e_permissoes import extrair_perfis_coresso
from apps.staging.models import PerfilCoressoStaging, SistemaStaging

pytestmark = pytest.mark.django_db
GRUPO = "abc12345-cdef-4abc-bdef-123456789abc"
VINCULO = {"gru_id": GRUPO.upper(), "login": "usuario", "sis_id": 1000}


@pytest.fixture
def perfil() -> PerfilCoressoStaging:
    """Prepara um perfil com UUID no formato da autorização do SGP."""
    sistema = SistemaStaging.objects.create(
        coresso_sis_id=1000, nome="SGP", kc_client_uuid="client-sgp"
    )
    return PerfilCoressoStaging.objects.create(
        coresso_gru_id=GRUPO,
        coresso_sis_id=1000,
        sistema=sistema,
        nome="Professor",
        kc_role_id="role-professor",
        kc_role_nome="Professor",
    )


@pytest.mark.parametrize("gravado", [GRUPO, GRUPO.upper()])
def test_atribui_em_lote_com_caixa_diferente(
    perfil: PerfilCoressoStaging, gravado: str
) -> None:
    """Atribui a role existente independentemente da grafia do UUID."""
    perfil.coresso_gru_id = gravado
    perfil.save()
    admin = MagicMock()
    admin.get_users.return_value = [{"id": "usuario-kc"}]
    vinculo = {**VINCULO, "gru_id": gravado.swapcase()}

    resultado = atribuir_client_roles_usuario_kc(admin, [vinculo])

    assert resultado == {"atribuidos": 1, "ignorados": 0, "erros": 0}
    admin.assign_client_role.assert_called_once_with(
        "usuario-kc",
        "client-sgp",
        [{"id": "role-professor", "name": "Professor"}],
    )


def test_sincroniza_usuario_com_uuid_maiusculo(
    perfil: PerfilCoressoStaging,
) -> None:
    """Reutiliza a mesma role na sincronização individual."""
    admin = MagicMock()
    sistema = {"sis_id": 1000, "nome": "SGP", "grupos": [VINCULO]}
    _atribuir_roles_sistema(admin, "usuario-kc", sistema)
    admin.assign_client_role.assert_called_once_with(
        "usuario-kc",
        "client-sgp",
        [{"id": "role-professor", "name": "Professor"}],
    )


@override_settings(CORESSO_DB_SERVIDOR="local")
def test_extracao_reutiliza_perfil_existente(
    perfil: PerfilCoressoStaging,
) -> None:
    """Preserva o mapeamento do Keycloak após extrair o mesmo grupo."""
    with patch("pyodbc.connect") as conectar:
        cursor = conectar.return_value.cursor.return_value
        cursor.description = [("gru_id",), ("gru_nome",), ("sis_id",)]
        cursor.fetchall.return_value = [(GRUPO.upper(), "Professor", 1000)]
        assert extrair_perfis_coresso() == 1

    unico = PerfilCoressoStaging.objects.get()
    assert unico.pk == perfil.pk
    assert unico.coresso_gru_id == GRUPO
    assert unico.kc_role_id == "role-professor"


def test_nao_atribui_perfil_ambiguo(perfil: PerfilCoressoStaging) -> None:
    """Evita escolher uma role arbitrária quando há dois cadastros."""
    PerfilCoressoStaging.objects.create(
        coresso_gru_id=GRUPO.upper(),
        coresso_sis_id=1000,
        sistema=perfil.sistema,
        nome="Outro",
        kc_role_id="outra-role",
    )
    admin = MagicMock()
    resultado = atribuir_client_roles_usuario_kc(admin, [VINCULO])
    assert resultado["ignorados"] == 1
    admin.get_users.assert_not_called()
    admin.assign_client_role.assert_not_called()


@pytest.mark.parametrize(
    ("filtro", "encontrado"),
    [(GRUPO.upper(), True), ("api-1000-PROFESSOR", False)],
)
@override_settings(API_KEY="teste", API_KEY_HEADER="X-API-Key")
def test_filtro_de_perfil_so_ignora_caixa_para_uuid(
    perfil: PerfilCoressoStaging,
    filtro: str,
    encontrado: bool,
) -> None:
    """Preserva a distinção entre as roles internas da API."""
    if filtro.startswith("api-"):
        perfil.coresso_gru_id = "api-1000-Professor"
        perfil.save()
    with (
        patch("apps.controle_etl.orquestrador_kc.obter_admin_keycloak"),
        patch(
            "apps.controle_etl.orquestrador_kc.provisionar_role_client_kc",
            return_value={"acao": "atualizado"},
        ) as provisionar,
    ):
        resposta = APIClient().post(
            "/identidade-etl/api/v1/etl/perfis/provisionar/",
            {"coresso_gru_id": filtro},
            format="json",
            HTTP_X_API_KEY="teste",
        )
    assert resposta.status_code == 200
    assert provisionar.called is encontrado
