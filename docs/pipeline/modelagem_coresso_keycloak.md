# CoreSSO → Keycloak

O ETL transforma os dados do CoreSSO em usuários e autorização no realm
definido por `KEYCLOAK_REALM`.

## Equivalência

| CoreSSO | Keycloak | Significado |
| --- | --- | --- |
| `SYS_Usuario` + `PES_Pessoa` + `PES_PessoaDocumento` | **User** | Conta com nome, e-mail, CPF e situação de acesso. |
| `SYS_Sistema` | **Client** | Aplicação à qual pertencem os perfis e módulos. |
| `SYS_Grupo` | **Client Role** | Perfil de acesso dentro da aplicação. |
| `SYS_UsuarioGrupo` | **Role mapping** do usuário | Atribuição do perfil ao usuário no client correspondente. |
| `SYS_Modulo` | **Resource** | Funcionalidade protegida da aplicação. |
| `grp_consultar`, `grp_inserir`, `grp_excluir`, `grp_alterar` | **Scopes** `consultar`, `inserir`, `excluir`, `alterar` | Ações possíveis sobre um módulo. |
| Perfil de `SYS_Grupo` | **Role-based Policy** | Condição que exige a role daquele perfil. |
| `SYS_GrupoPermissao` — perfil + módulo + ações concedidas | **Scope-based Permission** | Liga a policy do perfil ao resource e aos scopes permitidos. |
| `SYS_Visao` + `SYS_VisaoModulo` | Filtro na extração | Delimitam os módulos elegíveis para o perfil; não geram objetos próprios. |

**Escopo atual:** usuários, clients e client roles atendem aos sistemas
extraídos. A carga de resources, scopes, policies e permissions está
implementada para o **SGP (`sis_id = 1000`)**.

## Identificadores e regras

- O Keycloak gera seus próprios IDs. Os IDs de origem ficam nos atributos
  `coresso_sis_id` do client, `coresso_gru_id` da role e `coresso_mod_id`
  do resource. A role também mantém `coresso_vis_id`.
- `mod_idPai` determina o atributo `modulo_raiz` do resource. Os módulos
  permanecem como resources individuais; o endpoint legado retorna apenas raízes.
- Somente perfis ativos recebem concessões. Uma nova carga atualiza as ações
  e remove concessões revogadas administradas pelo ETL, preservando as roles
  e os vínculos dos usuários.
- O grupo de acesso do CoreSSO equivale a uma **client role**. Os **Groups**
  organizacionais e as **realm roles** de cargo/função pertencem a outras
  regras do ETL.

## Exemplo

Se o perfil **Gestor** pode consultar e alterar o módulo **Alunos**:

```text
User → role Gestor → policy do Gestor
                           ↓
                 permission Gestor + Alunos
                           ↓
                 resource Alunos
                 scopes: consultar, alterar
```

Os códigos numéricos exigidos pelo legado vêm de `public.modulos`, no
**EOL DB APOIO**, e ficam no **MS-Token**. O Gateway consulta as concessões
no Keycloak e solicita ao MS-Token a tradução de módulo + ação para esses códigos.

## Diagnóstico de falhas

Falhas na sincronização de permissões registram a etapa, o ID da execução
e o traceback no log e em `etl_rastreio_tentativa`, com credenciais configuradas
ocultadas. A resposta HTTP permanece genérica. O total de erros representa
os perfis da carga interrompida, não uma exceção individual por perfil.
