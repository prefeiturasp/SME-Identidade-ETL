"""Provisionamento idempotente de autorização por módulo no Keycloak."""

import json
from typing import Any
from uuid import uuid4

from django.conf import settings
from keycloak.exceptions import KeycloakPutError, raise_error_from_response

from apps.controle_etl.orquestrador_kc import provisionar_client_kc
from apps.extracao.services.grupos_e_permissoes import _slugificar_role
from apps.staging.models import PerfilCoressoStaging, SistemaStaging

ACOES = {1: "consultar", 2: "inserir", 3: "excluir", 4: "alterar"}
PREFIXO_ACESSO = "identidade:acesso:"
PREFIXO_POLITICA = "identidade:perfil:"
PREFIXO_RECURSO = "identidade:modulo:"


class ProvisionadorAutorizacao:
    """Provisiona RBAC preservando objetos externos à carga do ETL."""

    def __init__(self, admin: Any, sistema: SistemaStaging) -> None:
        """Recebe o cliente administrativo e o sistema bloqueado."""
        self.admin = admin
        self.sistema = sistema
        self.client_id = ""

    def _alterar(self, caminho: str, dados: dict[str, Any]) -> None:
        """Atualiza um objeto aceitando os status de sucesso da Admin API."""
        url = (
            f"admin/realms/{self.admin.connection.realm_name}/clients/"
            f"{self.client_id}/authz/resource-server/{caminho}"
        )
        resposta = self.admin.connection.raw_put(url, data=json.dumps(dados))
        raise_error_from_response(
            resposta, KeycloakPutError, expected_codes=[200, 201, 204]
        )

    def definir_estado(self, estado: str) -> None:
        """Publica o estado da carga sem substituir atributos do client."""
        atual = self.admin.get_client(self.client_id)
        atributos = dict(atual.get("attributes") or {})
        atributos["identidade.authz.status"] = estado
        if estado == "carregando":
            atributos["identidade.authz.versao"] = str(uuid4())
        atual["attributes"] = atributos
        self.admin.update_client(self.client_id, atual)

    def _preparar_client(self) -> None:
        """Resolve o client de origem e habilita a autorização nativa."""
        clients = [
            item
            for item in self.admin.get_clients()
            if (item.get("attributes") or {}).get("coresso_sis_id")
            == str(self.sistema.coresso_sis_id)
        ]
        if len(clients) > 1:
            raise ValueError("Sistema com clients ambíguos no Keycloak.")
        if clients:
            self.client_id = clients[0]["id"]
        else:
            self.client_id = provisionar_client_kc(self.admin, self.sistema)[
                "kc_uuid"
            ]
        atual = self.admin.get_client(self.client_id)
        if not atual.get("authorizationServicesEnabled"):
            self.admin.update_client(
                self.client_id,
                {
                    **atual,
                    "authorizationServicesEnabled": True,
                    "serviceAccountsEnabled": True,
                },
            )
            self._remover_padrao_inicial()
        self.sistema.kc_client_uuid = self.client_id
        self.sistema.kc_client_id = atual["clientId"]
        self.sistema.kc_realm = settings.KEYCLOAK_REALM
        self.sistema.situacao_provisionamento = (
            SistemaStaging.SituacaoProvisionamento.PROVISIONADO
        )
        self.sistema.save()
        self.definir_estado("carregando")

    def _remover_padrao_inicial(self) -> None:
        """Retira concessões padrão do novo resource server."""
        for item in self.admin.get_client_authz_permissions(self.client_id):
            if item["name"] == "Default Permission":
                self.admin.delete_client_authz_policy(
                    self.client_id, item["id"]
                )
        for item in self.admin.get_client_authz_policies(self.client_id):
            if item["name"] == "Default Policy":
                self.admin.delete_client_authz_policy(
                    self.client_id, item["id"]
                )
        for item in self.admin.get_client_authz_resources(self.client_id):
            if item["name"] == "Default Resource":
                self.admin.delete_client_authz_resource(
                    self.client_id, item["_id"]
                )

    def _scopes(self) -> dict[int, str]:
        """Garante os quatro scopes de ação compartilhados pelos módulos."""
        atuais = {
            item["name"]: item
            for item in self.admin.get_client_authz_scopes(self.client_id)
        }
        resultado = {}
        for acao, nome in ACOES.items():
            scope = atuais.get(nome)
            if scope is None:
                scope = self.admin.create_client_authz_scopes(
                    self.client_id, {"name": nome}
                )
            resultado[acao] = scope["id"]
        return resultado

    def _recursos(
        self, modulos: list[dict[str, Any]], scopes: dict[int, str]
    ) -> dict[int, str]:
        """Atualiza os recursos preservando os identificadores de origem."""
        atuais = {
            item["name"]: item
            for item in self.admin.get_client_authz_resources(self.client_id)
        }
        resultado = {}
        for modulo in modulos:
            nome = (
                f"{PREFIXO_RECURSO}{self.sistema.coresso_sis_id}:"
                f"{modulo['id']}"
            )
            dados = {
                "name": nome,
                "displayName": modulo["nome"],
                "type": "urn:sme:modulo",
                "attributes": {
                    "coresso_sis_id": [str(self.sistema.coresso_sis_id)],
                    "coresso_mod_id": [str(modulo["id"])],
                    "modulo_raiz": [
                        "true" if modulo["pai"] is None else "false"
                    ],
                },
                "scopes": [
                    {"id": identificador, "name": ACOES[acao]}
                    for acao, identificador in scopes.items()
                ],
            }
            if nome in atuais:
                recurso_id = atuais[nome]["_id"]
                self._alterar(f"resource/{recurso_id}", dados)
            else:
                recurso_id = self.admin.create_client_authz_resource(
                    self.client_id, dados
                )["_id"]
            resultado[modulo["id"]] = recurso_id
        return resultado

    def _politicas(self, perfis: list[dict[str, Any]]) -> dict[str, str]:
        """Relaciona cada perfil original a uma policy de sua client role."""
        roles = self.admin.get_client_roles(
            self.client_id, brief_representation=False
        )
        atuais = {
            item["name"]: item
            for item in self.admin.get_client_authz_policies(self.client_id)
        }
        resultado = {}
        for perfil in perfis:
            role = self._role(perfil, roles)
            nome = PREFIXO_POLITICA + perfil["id"]
            dados = {
                "name": nome,
                "type": "role",
                "logic": "POSITIVE",
                "roles": [{"id": role["id"], "required": True}],
            }
            if nome in atuais:
                politica_id = atuais[nome]["id"]
                self._alterar(f"policy/role/{politica_id}", dados)
            else:
                politica_id = self.admin.create_client_authz_role_based_policy(
                    self.client_id, dados
                )["id"]
            resultado[perfil["id"]] = politica_id
        return resultado

    def _role(
        self, perfil: dict[str, Any], roles: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Preserva a role provisionada e atualiza os metadados do perfil."""
        candidatas = [
            item
            for item in roles
            if str(
                ((item.get("attributes") or {}).get("coresso_gru_id") or [""])[
                    0
                ]
            ).lower()
            == perfil["id"]
        ]
        if len(candidatas) > 1:
            raise ValueError("Perfil com roles ambíguas.")
        nome = (
            candidatas[0]["name"]
            if candidatas
            else _slugificar_role(perfil["nome"])
        )
        if not candidatas and any(item["name"] == nome for item in roles):
            raise ValueError("Nome de role já utilizado por outro perfil.")
        dados = {
            "name": nome,
            "description": perfil["nome"],
            "attributes": {
                "coresso_gru_id": [perfil["id"]],
                "coresso_sis_id": [str(self.sistema.coresso_sis_id)],
                "coresso_vis_id": [str(perfil["visao"])],
                "identidade.ativo": ["true" if perfil["ativo"] else "false"],
            },
        }
        if candidatas:
            dados["attributes"] = {
                **(candidatas[0].get("attributes") or {}),
                **dados["attributes"],
            }
            self.admin.update_client_role(self.client_id, nome, dados)
        else:
            self.admin.create_client_role(self.client_id, dados)
        role: dict[str, Any] = self.admin.get_client_role(self.client_id, nome)
        if not candidatas:
            roles.append(role)
        PerfilCoressoStaging.objects.update_or_create(
            coresso_gru_id__iexact=perfil["id"],
            defaults={
                "coresso_gru_id": perfil["id"],
                "sistema": self.sistema,
                "coresso_sis_id": self.sistema.coresso_sis_id,
                "nome": perfil["nome"],
                "situacao": 1 if perfil["ativo"] else 2,
                "kc_role_nome": nome,
                "kc_role_id": role["id"],
                "situacao_provisionamento": (
                    PerfilCoressoStaging.SituacaoProvisionamento.PROVISIONADO
                ),
            },
        )
        return role

    def sincronizar(self, carga: dict[str, Any]) -> dict[str, int]:
        """Reconcilia as concessões do ETL, incluindo revogações.

        Args:
            carga: Sistema, perfis, módulos e acessos completos do CoreSSO.

        Returns:
            Totais de perfis, recursos e concessões provisionados.
        """
        self._preparar_client()
        scopes = self._scopes()
        recursos = self._recursos(carga["modulos"], scopes)
        politicas = self._politicas(carga["perfis"])
        atuais = {
            item["name"]: item
            for item in self.admin.get_client_authz_permissions(self.client_id)
        }
        desejadas = set()
        for acesso in carga["acessos"]:
            nome = (
                f"{PREFIXO_ACESSO}{acesso['perfil_id']}:{acesso['modulo_id']}"
            )
            dados = {
                "name": nome,
                "type": "scope",
                "logic": "POSITIVE",
                "decisionStrategy": "UNANIMOUS",
                "resources": [recursos[acesso["modulo_id"]]],
                "scopes": [scopes[acao] for acao in acesso["acoes"]],
                "policies": [politicas[acesso["perfil_id"]]],
            }
            if nome in atuais:
                self._alterar(f"permission/scope/{atuais[nome]['id']}", dados)
            else:
                self.admin.create_client_authz_scope_permission(
                    dados, self.client_id
                )
            desejadas.add(nome)
        self._remover_obsoletos(atuais, desejadas, recursos, politicas)
        return {
            "perfis": len(politicas),
            "recursos": len(recursos),
            "concessoes": len(desejadas),
        }

    def _remover_obsoletos(
        self,
        atuais: dict[str, Any],
        desejadas: set[str],
        recursos: dict[int, str],
        politicas: dict[str, str],
    ) -> None:
        """Remove os objetos obsoletos administrados pelo ETL."""
        for nome, item in atuais.items():
            if nome.startswith(PREFIXO_ACESSO) and nome not in desejadas:
                self.admin.delete_client_authz_policy(
                    self.client_id, item["id"]
                )
        for item in self.admin.get_client_authz_policies(self.client_id):
            if (
                item["name"].startswith(PREFIXO_POLITICA)
                and item["id"] not in politicas.values()
            ):
                self.admin.delete_client_authz_policy(
                    self.client_id, item["id"]
                )
        for item in self.admin.get_client_authz_resources(self.client_id):
            if (
                item["name"].startswith(PREFIXO_RECURSO)
                and item["_id"] not in recursos.values()
            ):
                self.admin.delete_client_authz_resource(
                    self.client_id, item["_id"]
                )
