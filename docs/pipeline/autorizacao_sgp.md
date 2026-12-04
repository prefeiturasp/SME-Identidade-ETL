# Autorização e parâmetros SGP de APOIO

## Objetivo

Disponibilizar no MS-Token os grupos, os mapeamentos de autorização e os
parâmetros necessários à compatibilidade SGP. Essa carga é independente do
provisionamento de usuários e não consulta o Keycloak nem a API legada.

## Executar

```bash
python manage.py sincronizar_autorizacao_sgp
```

A mesma carga pode ser disparada pela API autenticada do ETL, sem corpo:

```http
POST /identidade-etl/api/v1/etl/autorizacao-sgp/sincronizar/
X-API-Key: <chave-do-etl>
```

A resposta `200` confirma a conclusão e apresenta os totais por tabela.
A execução é síncrona. Falhas de leitura, publicação ou confirmação
retornam `502`, sem expor detalhes das conexões.

Publicar primeiro a versão do MS-Token com as migrations e as novas seções
do lote. O comando é manual e não altera o agendamento do pipeline existente.

| Configuração | Uso |
| --- | --- |
| `ApiEolConnection` ou `API_EOL_DB_URL` | PostgreSQL de APOIO, pela conexão existente |
| `TOKEN_MS_URL` | Base do MS-Token usada pelo cliente atual, incluindo o prefixo de publicação quando necessário |
| `TOKEN_MS_API_KEY` e `TOKEN_MS_API_KEY_HEADER` | Autenticação da publicação |

## Origem, transformação e destino

| Origem em APOIO | Seção publicada | Destino no MS-Token |
| --- | --- | --- |
| `modulos` | `codigos_permissoes_sgp` | `CodigoPermissaoSGP` |
| `grupos` | `grupos_sgp` | `GrupoSGP` |
| `grupocargos` | `grupos_cargos_sgp` | `GrupoCargoSGP` |
| `grupofuncoesatividades` | `grupos_funcoes_atividade_sgp` | `GrupoFuncaoAtividadeSGP` |
| `grupofuncaoexterna` | `grupos_funcoes_externas_sgp` | `GrupoFuncaoExternaSGP` |
| `permissoes` | `grupos_permissoes_sgp` | `PermissaoGrupoSGP` |
| `parametros` | `parametros_sgp` | `ParametroSGP` |

A extração usa uma única conexão e transação somente leitura com isolamento
REPEATABLE READ. Não usa watermark nem `ETL_LOTE_MAXIMO`, pois publica um
snapshot completo. Os metadados não são gravados no staging do ETL.

O GUID dos grupos é normalizado para texto, sem consolidar registros que
compartilhem o mesmo GUID. Códigos, funções nulas e valores textuais dos
parâmetros são preservados. Os códigos com ação de 1 a 4 são importados
inclusive quando `idmodcoresso` é nulo.

Em `permissoes`, `idmodulo` referencia `modulos.id`. O ETL envia esse valor
como `permissao_codigo`; o MS-Token resolve o ID interno do catálogo.
Não envia esse valor como se fosse o identificador do módulo CoreSSO.
Referências ausentes são rejeitadas pelo MS-Token, sem omitir associações
silenciosamente.

A associação de grupo com permissão é preservada para compatibilidade.
As concessões de acesso continuam no provedor de autorização.

## Parâmetros

Os registros de `public.parametros` são importados e disponibilizados
no MS-Token, exceto `tokenLimpaCache`, descartado na consulta de origem.
Valores vazios, nulos e espaços são preservados, sem interpretação de CSV/JSON. A carga reconcilia o conjunto
completo; parâmetros ausentes no snapshot são removidos do destino.

## Publicação e confirmação

Uma chamada ao endpoint `autorizacao-sgp/push-batch/` envia as sete
listas em campos separados na raiz e o identificador da execução. O cliente mantém o retry existente
para falhas transitórias e repete o mesmo conteúdo.

A gravação no destino usa operações em lote de até 500 registros,
preservando os IDs existentes. As tabelas SGP usam a rota dedicada e não
compartilham o corpo da requisição com atributos de usuários.

O MS-Token valida os conjuntos completos e seus relacionamentos antes de
gravar, aplica o lote em uma transação e reconcilia exclusões. Listas vazias
representam snapshots vazios; não representam falha de extração.

O comando exige a confirmação exata de `processados` para códigos,
parâmetros e cada uma das cinco listas de autorização. Só então marca
sucesso. O total da execução soma todos os registros desses sete conjuntos.

A execução é registrada em `ExecucaoETL`, com fonte `eol_db_apoio` e
disparador `sincronizar_autorizacao_sgp`. Em falha, registra etapa e tipo
da exceção em `RastreioTentativa`, sem guardar mensagens de drivers
potencialmente contendo credenciais. Uma falha não é convertida em carga
vazia.

## Consumo

O MS-Token expõe as consultas autenticadas documentadas na história:
grupos, cargos por grupo, funções de atividade, funções externas,
permissões por grupo, códigos de permissão e parâmetros. As projeções atuais de usuários
continuam no app `perfil`.
