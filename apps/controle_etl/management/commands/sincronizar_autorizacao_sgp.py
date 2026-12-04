"""Carga dos parâmetros e mapeamentos SGP de APOIO."""

from typing import Any

from django.core.management.base import BaseCommand, CommandError

from apps.controle_etl.services.autorizacao_sgp import (
    sincronizar_autorizacao_sgp,
)


class Command(BaseCommand):
    """Executa a carga integral de autorização e parâmetros SGP."""

    help = "Sincroniza parâmetros e mapeamentos de APOIO para o MS-Token."

    def handle(self, *args: Any, **options: Any) -> None:
        """Publica o snapshot e apresenta os totais confirmados.

        Args:
            args: Argumentos posicionais do comando Django.
            options: Opções fornecidas pelo Django.

        Raises:
            CommandError: Em falha de leitura, publicação ou confirmação.
        """
        try:
            resultado = sincronizar_autorizacao_sgp()
        except Exception:
            raise CommandError(
                "Falha na carga SGP. Consulte a execução ETL."
            ) from None
        self.stdout.write(self.style.SUCCESS(str(resultado)))
