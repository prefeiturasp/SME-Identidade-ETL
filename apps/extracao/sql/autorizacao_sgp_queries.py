"""Consultas de autorização SGP no CoreSSO e em APOIO."""

GRUPOS = """
    SELECT id, guidperfil AS guid_perfil, nome,
           idabrangencia AS abrangencia_codigo, ehperfilmanual AS perfil_manual
    FROM public.grupos ORDER BY id
"""
CARGOS = """
    SELECT idgrupo AS grupo, cargo AS cargo_codigo
    FROM public.grupocargos ORDER BY idgrupo, cargo
"""
FUNCOES_ATIVIDADE = """
    SELECT id, idgrupo AS grupo,
           cdtipofuncaoatividade AS funcao_atividade_codigo
    FROM public.grupofuncoesatividades ORDER BY id
"""
FUNCOES_EXTERNAS = """
    SELECT idgrupo AS grupo, funcaoexterna AS funcao_externa_codigo
    FROM public.grupofuncaoexterna ORDER BY idgrupo, funcaoexterna
"""
PERMISSOES = """
    SELECT idgrupo AS grupo, idmodulo AS permissao_codigo
    FROM public.permissoes ORDER BY idgrupo, idmodulo
"""
CODIGOS_PERMISSOES_SGP = """
    SELECT id AS codigo, idmodcoresso AS modulo_id, idacao AS acao
    FROM public.modulos WHERE idacao IN (1, 2, 3, 4) ORDER BY id
"""
PARAMETROS = """
    SELECT nome, valor FROM public.parametros
    WHERE nome IS DISTINCT FROM 'tokenLimpaCache'
    ORDER BY nome
"""

SISTEMA_SGP = "SELECT sis_id, sis_nome FROM SYS_Sistema WHERE sis_id = 1000"

PERFIS_SGP = (
    "SELECT gru_id, gru_nome, gru_situacao, vis_id "
    "FROM SYS_Grupo WHERE sis_id = 1000"
)

MODULOS_SGP = (
    "SELECT mod_id, mod_nome, mod_idPai FROM SYS_Modulo WHERE sis_id = 1000"
)

ACESSOS_PERFIS_SGP = """
    SELECT grp.gru_id, modulo.mod_id,
           gruper.grp_consultar, gruper.grp_inserir,
           gruper.grp_excluir, gruper.grp_alterar
    FROM SYS_Grupo grp
    INNER JOIN SYS_Visao visao ON visao.vis_id = grp.vis_id
    INNER JOIN SYS_VisaoModulo vismod
        ON vismod.vis_id = visao.vis_id AND vismod.sis_id = grp.sis_id
    INNER JOIN SYS_GrupoPermissao gruper
        ON gruper.gru_id = grp.gru_id AND gruper.sis_id = grp.sis_id
    INNER JOIN SYS_Modulo modulo
        ON modulo.mod_id = gruper.mod_id AND modulo.mod_id = vismod.mod_id
        AND modulo.sis_id = grp.sis_id
    WHERE grp.gru_situacao = 1 AND grp.sis_id = 1000
"""
