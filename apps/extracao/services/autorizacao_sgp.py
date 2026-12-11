"""Extração de autorização e parâmetros SGP de APOIO."""

from typing import Any

from apps.extracao.sql import autorizacao_sgp_queries as queries
from config import conexoes_db


def extrair_autorizacao_sgp() -> dict[str, Any]:
    """Extrai todos os conjuntos em uma transação somente leitura.

    Returns:
        Snapshot com códigos, grupos, relações e parâmetros de APOIO.

    Raises:
        ValueError: Se a conexão ou as colunas retornadas forem inválidas.
        psycopg2.Error: Se a conexão ou a consulta de origem falhar.
    """
    conexao = conexoes_db.conectar_eol_db_apoio()
    try:
        conexao.set_session(readonly=True, isolation_level="REPEATABLE READ")
        autorizacao = {}
        with conexao.cursor() as cursor:
            for secao, consulta in (
                ("grupos_sgp", queries.GRUPOS),
                ("grupos_cargos_sgp", queries.CARGOS),
                ("grupos_funcoes_atividade_sgp", queries.FUNCOES_ATIVIDADE),
                ("grupos_funcoes_externas_sgp", queries.FUNCOES_EXTERNAS),
                ("grupos_permissoes_sgp", queries.PERMISSOES),
                ("codigos_permissoes_sgp", queries.CODIGOS_PERMISSOES_SGP),
            ):
                autorizacao[secao] = _ler_registros(cursor, consulta)
            for grupo in autorizacao["grupos_sgp"]:
                grupo["guid_perfil"] = str(grupo["guid_perfil"])
            cursor.execute(queries.PARAMETROS)
            parametros = [
                {"nome": nome, "valor": valor}
                for nome, valor in cursor.fetchall()
            ]
        return {
            **autorizacao,
            "parametros_sgp": parametros,
        }
    finally:
        conexao.close()


def _ler_registros(cursor: Any, consulta: str) -> list[dict[str, Any]]:
    """Lê registros pelos nomes das colunas na transação do chamador.

    Args:
        cursor: Cursor aberto na conexão de APOIO.
        consulta: Consulta com os aliases dos campos de destino.

    Returns:
        Registros com os nomes e valores retornados pela consulta.

    Raises:
        ValueError: Se a quantidade de colunas e valores divergir.
        psycopg2.Error: Se a consulta de origem falhar.
    """
    cursor.execute(consulta)
    campos = [coluna[0] for coluna in cursor.description]
    return [
        dict(zip(campos, linha, strict=True)) for linha in cursor.fetchall()
    ]
