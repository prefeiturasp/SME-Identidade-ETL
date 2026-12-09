# Autenticação administrativa no Keycloak

## Objetivo

Autenticar o SME-Identidade-ETL na Admin REST API do Keycloak por meio de
uma Service Account (M2M — Machine-to-Machine), utilizando o fluxo OAuth 2.0
`client_credentials`, com identidade própria e permissões administrativas
restritas aos realms e operações necessários ao provisionamento.

---

## Configuração

As configurações são centralizadas em `config/settings.py`:

| Variável de ambiente | Finalidade |
|---|---|
| `KEYCLOAK_URL_SERVIDOR` | URL base do Keycloak |
| `KEYCLOAK_REALM` | Realm de destino |
| `KEYCLOAK_ETL_CLIENT_ID` | Identificador do client M2M no realm |
| `KEYCLOAK_ETL_CLIENT_SECRET` | Secret do client M2M |
| `KEYCLOAK_VERIFICAR_SSL` | Verificação do certificado TLS |

A configuração deve estar disponível na API e nos workers Celery que
acessam o Keycloak. O secret é fornecido pelo ambiente de execução e não
deve ser versionado ou registrado em logs.

### Client administrativo

| Configuração | Valor |
|---|---|
| Realm | REALM_KEYCLOAK |
| Client ID | ID_KEYCLOAK |
| Client type | OpenID Connect |
| Client authentication | ON |
| Service accounts roles | ON |
| Standard flow | OFF |
| Direct access grants | OFF |
| Implicit flow | OFF |
| Authorization | OFF |

---

## Fluxo de autenticação

`obter_admin_keycloak(realm)` em `apps/controle_etl/orquestrador_kc.py`
centraliza a inicialização de `KeycloakAdmin` via `python-keycloak`.
A biblioteca obtém o access token no realm e utiliza esse token
nas chamadas administrativas ao realm de destino.

| Parâmetro de `KeycloakAdmin` | Valor / finalidade |
|---|---|
| `client_id` | `KEYCLOAK_ETL_CLIENT_ID` |
| `client_secret_key` | `KEYCLOAK_ETL_CLIENT_SECRET` |
| `grant_type` | `client_credentials` |
| `user_realm_name` | realm emissor do token |
| `realm_name` | Realm informado ou `KEYCLOAK_REALM` — destino das operações |
| `verify` | `KEYCLOAK_VERIFICAR_SSL` |

O token é emitido por `POST /realms/master/protocol/openid-connect/token`.
As operações administrativas utilizam `/admin/realms/{realm}/...`.

### Realm de destino

O realm de destino pode ser informado pela API, pelos comandos Django ou
pelo contexto da execução ETL (`ExecucaoETL.realm_destino`). Quando não
informado à função, utiliza-se `KEYCLOAK_REALM`.

A Service Account autentica sempre no `master`. O Keycloak avalia as
permissões delegadas para cada realm de destino e rejeita operações não
autorizadas (HTTP 403).

---

## Permissões administrativas

As roles são atribuídas à Service Account do ETL a partir do client
administrativo `<realm>-realm`, localizado no `master`.
Cada realm de destino autorizado possui sua própria delegação de roles.

| Role | Finalidade |
|---|---|
| `manage-users` | Gerenciamento de usuários, senhas, grupos e vínculos |
| `manage-clients` | Gerenciamento de clients, client roles e recursos de autorização |
| `view-realm` | Consulta de realm roles |
| `view-authorization` | Consulta de recursos, scopes, políticas e permissões de autorização, quando exigida pelo modelo de autorização do servidor |

As operações de provisionamento estão em
`apps/controle_etl/orquestrador_kc.py`. A autorização por
módulo do SGP é gerenciada por `ProvisionadorAutorizacao` em
`apps/controle_etl/services/autorizacao.py`.

A Service Account não necessita de `admin`, `realm-admin`, `create-realm`,
`manage-realm`, `impersonation` ou permissões de administração de eventos.
As roles de gerenciamento concedem acesso aos respectivos tipos de
recurso no realm autorizado, não a recursos individuais.