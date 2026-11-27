"""Sincroniza autorização SGP e seu catálogo de códigos legados."""

from typing import Any

from django.core.management.base import BaseCommand

from apps.controle_etl.tasks import sincronizar_permissoes_perfis_sgp


class Command(BaseCommand):
    """Executa a carga completa a partir do CoreSSO e do EOL DB APOIO."""

    help = "Sincroniza autorização SGP no Keycloak e códigos no MS-Token."

    def handle(self, *args: Any, **options: Any) -> None:
        """Executa a carga e apresenta os totais confirmados."""
        resultado = sincronizar_permissoes_perfis_sgp()
        self.stdout.write(self.style.SUCCESS(str(resultado)))
