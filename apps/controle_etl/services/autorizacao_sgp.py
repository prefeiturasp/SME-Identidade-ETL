"""Publicação de autorização e parâmetros SGP no MS-Token."""

from typing import Any

from django.utils import timezone

from apps.controle_etl.cliente_token_ms import enviar_autorizacao_sgp
from apps.controle_etl.models import ExecucaoETL, RastreioTentativa
from apps.extracao.services.autorizacao_sgp import extrair_autorizacao_sgp


def _validar_confirmacao(resposta: Any, esperado: int, secao: str) -> None:
    """Exige confirmação integral de uma seção do snapshot.

    Args:
        resposta: Totais retornados pelo MS-Token.
        esperado: Quantidade de registros enviada.
        secao: Nome da seção para identificar uma falha.

    Raises:
        ValueError: Quando a confirmação estiver ausente ou incompleta.
    """
    processados = (
        resposta.get("processados") if isinstance(resposta, dict) else None
    )
    if type(processados) is not int or processados != esperado:
        raise ValueError(f"O MS-Token não confirmou a seção {secao}.")


def sincronizar_autorizacao_sgp() -> dict[str, Any]:
    """Sincroniza os catálogos de APOIO e registra o resultado da carga.

    Returns:
        Confirmações de códigos, mapeamentos e parâmetros.

    Raises:
        ValueError: Se a configuração ou a confirmação do lote for inválida.
        psycopg2.Error: Se a leitura de APOIO falhar.
        httpx.HTTPError: Se a publicação no MS-Token falhar.
        django.db.DatabaseError: Se o registro da execução ou tentativa falhar.
    """
    execucao = ExecucaoETL.objects.create(
        fonte="eol_db_apoio",
        tipo_disparo=ExecucaoETL.TipoDisparo.MANUAL,
        situacao=ExecucaoETL.Situacao.EXECUTANDO,
        iniciado_em=timezone.now(),
        disparado_por="sincronizar_autorizacao_sgp",
        observacao="Parâmetros e mapeamentos de APOIO para o SGP.",
    )
    etapa = "extrair_autorizacao_sgp"
    try:
        carga = extrair_autorizacao_sgp()
        tamanhos = {
            secao: len(registros) for secao, registros in carga.items()
        }
        total = sum(tamanhos.values())
        execucao.total_extraido = total
        execucao.save(update_fields=["total_extraido", "atualizado_em"])
        etapa = "publicar_autorizacao_sgp"
        resposta = enviar_autorizacao_sgp(
            carga, id_execucao=str(execucao.id_execucao)
        )
        etapa = "validar_confirmacao"
        for secao, quantidade in tamanhos.items():
            _validar_confirmacao(resposta.get(secao), quantidade, secao)
        execucao.total_carregado = total
        execucao.marcar_finalizada(ExecucaoETL.Situacao.SUCESSO)
        return resposta
    except Exception as erro:
        execucao.total_erros = max(1, execucao.total_extraido)
        execucao.marcar_finalizada(ExecucaoETL.Situacao.FALHA)
        RastreioTentativa.objects.create(
            id_execucao=str(execucao.id_execucao),
            nome_tarefa="sincronizar_autorizacao_sgp",
            numero_tentativa=1,
            erro=f"etapa={etapa}; tipo={type(erro).__name__}",
        )
        raise
