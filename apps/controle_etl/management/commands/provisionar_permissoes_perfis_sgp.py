"""Provisiona a autorização SGP no Keycloak."""

from typing import Any

from django.core.management.base import BaseCommand

from apps.controle_etl.tasks import provisionar_permissoes_perfis_sgp


class Command(BaseCommand):
    """Executa o provisionamento de autorização a partir do CoreSSO."""

    help = "Provisiona perfis, módulos e concessões SGP no Keycloak."

    def handle(self, *args: Any, **options: Any) -> None:
        """Executa o provisionamento e apresenta os totais.

        Args:
            *args: Argumentos posicionais do comando.
            **options: Opções fornecidas pelo Django.
        """
        resultado = provisionar_permissoes_perfis_sgp()
        self.stdout.write(self.style.SUCCESS(str(resultado)))
