"""Testes para apps.extracao.tasks."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from apps.extracao.dtos import (
    RegistroIdentidade,
    VinculoServidor,
)
from apps.extracao.services.alunos import (
    extrair_eol_alunos,
)
from apps.extracao.services.base import (
    _atualizar_watermark,
    _obter_watermark,
    _sanitizar_cpf,
    _sanitizar_email,
)
from apps.extracao.services.grupos_e_permissoes import (
    _slugificar_role,
    buscar_grupos_coresso_por_login,
    buscar_permissoes_usuario_coresso,
    extrair_perfis_coresso,
    extrair_vinculos_usuario_grupo_coresso,
)
from apps.extracao.services.sistemas import (
    extrair_sistemas_coresso,
)
from apps.extracao.services.usuarios import (
    _extrair_coresso_por_identificadores,
    _extrair_vinculos_servidor_se1426,
    _montar_resultado_usuario,
    buscar_dados_usuario_coresso,
    extrair_coresso,
    extrair_vinculos_se1426,
)
from config.conexoes_db import (
    _string_conexao_coresso,
    _string_conexao_se1426,
)

_SEM_VINCULOS_SERVIDOR = (
    "apps.extracao.services.usuarios._extrair_vinculos_servidor_se1426"
)

_ID_CORESSO = "11111111-2222-4333-8444-555555555555"

# ---------------------------------------------------------------------------
# RegistroIdentidade
# ---------------------------------------------------------------------------


class TestRegistroIdentidade:
    def test_campos_obrigatorios(self) -> None:
        reg = RegistroIdentidade(fonte="se1426", tipo="servidor")
        assert reg.fonte == "se1426"
        assert reg.tipo == "servidor"
        assert reg.rf is None
        assert reg.dados_extras == {}

    def test_campos_completos(self) -> None:
        reg = RegistroIdentidade(
            fonte="coresso",
            tipo="terceiro",
            cpf="12345678901",
            nome="João Silva",
            email="joao@sme.sp.gov.br",
            situacao="ativo",
            tipo_acesso="legado-coresso",
            dados_extras={"login": "joao"},
        )
        assert reg.cpf == "12345678901"
        assert reg.dados_extras["login"] == "joao"

    def test_defaults_isolados(self) -> None:
        r1 = RegistroIdentidade(fonte="a", tipo="b")
        r2 = RegistroIdentidade(fonte="c", tipo="d")
        r1.dados_extras["x"] = 1
        assert "x" not in r2.dados_extras


# ---------------------------------------------------------------------------
# _sanitizar_cpf
# ---------------------------------------------------------------------------


class TestSanitizarCpf:
    def test_cpf_ja_limpo(self) -> None:
        assert _sanitizar_cpf("12345678901") == "12345678901"

    def test_cpf_com_mascara_ponto_traco(self) -> None:
        assert _sanitizar_cpf("123.456.789-01") == "12345678901"

    def test_cpf_com_espacos_nas_pontas(self) -> None:
        assert _sanitizar_cpf(" 43421373809 ") == "43421373809"

    def test_cpf_com_espacos_internos(self) -> None:
        assert _sanitizar_cpf("322 764 558  02") == "32276455802"

    def test_cpf_com_travessao_como_separador(self) -> None:
        assert _sanitizar_cpf("331970888 – 08") == "33197088808"

    def test_cpf_com_barra_como_separador(self) -> None:
        assert _sanitizar_cpf("228403998/73") == "22840399873"

    def test_none_retorna_none(self) -> None:
        assert _sanitizar_cpf(None) is None

    def test_string_vazia_retorna_none(self) -> None:
        assert _sanitizar_cpf("") is None

    def test_apenas_espacos_retorna_none(self) -> None:
        assert _sanitizar_cpf("   ") is None

    def test_apenas_caracteres_nao_numericos_retorna_none(self) -> None:
        assert _sanitizar_cpf("--- . ---") is None

    def test_valor_maior_que_11_digitos_e_truncado(self) -> None:
        assert _sanitizar_cpf("123456789012345") == "12345678901"

    def test_valor_numerico_inteiro(self) -> None:
        assert _sanitizar_cpf(12345678901) == "12345678901"


# ---------------------------------------------------------------------------
# _sanitizar_email
# ---------------------------------------------------------------------------


class TestSanitizarEmail:
    def test_email_valido(self) -> None:
        assert _sanitizar_email("joao@sme.sp.gov.br") == "joao@sme.sp.gov.br"

    def test_email_com_espacos_nas_pontas(self) -> None:
        assert _sanitizar_email(" joao@sme.sp.gov.br ") == "joao@sme.sp.gov.br"

    def test_sem_dominio_apos_arroba(self) -> None:
        assert _sanitizar_email("8bde384cd48ce311b1fe782bcb3d2d76@") is None

    def test_dominio_sem_ponto(self) -> None:
        assert _sanitizar_email("joao@sme") is None

    def test_sem_arroba(self) -> None:
        assert _sanitizar_email("joaosemarroba.com") is None

    def test_sem_parte_local(self) -> None:
        assert _sanitizar_email("@sme.sp.gov.br") is None

    def test_com_espaco_interno(self) -> None:
        assert _sanitizar_email("joao silva@sme.sp.gov.br") is None

    def test_none_retorna_none(self) -> None:
        assert _sanitizar_email(None) is None

    def test_string_vazia_retorna_none(self) -> None:
        assert _sanitizar_email("") is None


# ---------------------------------------------------------------------------
# _string_conexao_se1426 / _string_conexao_coresso
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestStringConexao:
    def test_se1426_contem_driver(self, settings: Any) -> None:
        settings.SE1426_DB_SERVIDOR = "srv-se"
        settings.SE1426_DB_NOME = "se1426"
        settings.SE1426_DB_USUARIO = "usr"
        settings.SE1426_DB_SENHA = "pwd"
        conn = _string_conexao_se1426()
        assert "FreeTDS" in conn
        assert "srv-se" in conn
        assert "se1426" in conn

    def test_coresso_contem_driver(self, settings: Any) -> None:
        settings.CORESSO_DB_SERVIDOR = "srv-core"
        settings.CORESSO_DB_NOME = "CoreSSO"
        settings.CORESSO_DB_USUARIO = "usr"
        settings.CORESSO_DB_SENHA = "pwd"
        conn = _string_conexao_coresso()
        assert "FreeTDS" in conn
        assert "srv-core" in conn


# ---------------------------------------------------------------------------
# Watermark
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestWatermark:
    def test_obter_watermark_sem_registro_retorna_none(self) -> None:
        resultado = _obter_watermark("fonte_inexistente")
        assert resultado is None

    def test_atualizar_e_obter_watermark(self) -> None:
        agora = datetime(2026, 1, 15, 12, 0, 0, tzinfo=UTC)
        _atualizar_watermark("se1426", agora, total_processado=100)
        recuperado = _obter_watermark("se1426")
        assert recuperado is not None

    def test_atualizar_watermark_acumula_total(self) -> None:
        from apps.controle_etl.models import MarcaDaguaExtracao

        _atualizar_watermark(
            "coresso",
            datetime(2026, 1, 1, tzinfo=UTC),
            total_processado=50,
        )
        _atualizar_watermark(
            "coresso",
            datetime(2026, 1, 2, tzinfo=UTC),
            total_processado=30,
        )
        marca = MarcaDaguaExtracao.objects.get(fonte="coresso")
        assert marca.total_processado == 80

    def test_atualizar_watermark_salva_pagina(self) -> None:
        from apps.controle_etl.models import MarcaDaguaExtracao

        _atualizar_watermark(
            "eol_alunos",
            datetime(2026, 1, 1, tzinfo=UTC),
            total_processado=200,
            ultima_pagina=4,
        )
        marca = MarcaDaguaExtracao.objects.get(fonte="eol_alunos")
        assert marca.ultima_pagina == 4


# ---------------------------------------------------------------------------
# _iterar_com_watermark
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# extrair_vinculos_se1426
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestExtrairVinculosSe1426:
    def test_sem_configuracao_chama_api(self, settings: Any) -> None:
        settings.SE1426_DB_SERVIDOR = ""
        settings.SE1426_API_URL = "https://api.test"
        settings.SE1426_API_TOKEN = "tok"
        settings.SE1426_API_TIMEOUT = 30

        payload_api = {
            "results": [
                {
                    "rf": "1234567",
                    "nome": "Ana Lima",
                    "cpf": "11122233344",
                    "email": "ana@sme.sp.gov.br",
                    "situacao": "ativo",
                }
            ],
            "next": None,
        }

        mock_resp = MagicMock()
        mock_resp.json.return_value = payload_api
        mock_resp.raise_for_status.return_value = None

        with patch("httpx.Client") as mock_client_cls:
            mock_client = MagicMock()
            mock_client.__enter__ = MagicMock(return_value=mock_client)
            mock_client.__exit__ = MagicMock(return_value=False)
            mock_client.get.return_value = mock_resp
            mock_client_cls.return_value = mock_client

            registros = list(extrair_vinculos_se1426())

        assert len(registros) == 1
        assert registros[0].rf == "1234567"
        assert registros[0].fonte == "se1426"
        assert registros[0].tipo == "servidor"

    def test_propaga_falha_da_api(self, settings: Any) -> None:
        settings.SE1426_DB_SERVIDOR = ""
        settings.SE1426_API_URL = "https://api.test"
        settings.SE1426_API_TOKEN = "tok"
        settings.SE1426_API_TIMEOUT = 30

        with patch("httpx.Client") as mock_client_cls:
            mock_client = MagicMock()
            mock_client.__enter__ = MagicMock(return_value=mock_client)
            mock_client.__exit__ = MagicMock(return_value=False)
            mock_client.get.side_effect = Exception("timeout")
            mock_client_cls.return_value = mock_client

            with pytest.raises(Exception, match="timeout"):
                list(extrair_vinculos_se1426())

    def test_data_referencia_sobrepoe_watermark(self, settings: Any) -> None:
        settings.SE1426_DB_SERVIDOR = ""
        settings.SE1426_API_URL = "https://api.test"
        settings.SE1426_API_TOKEN = "tok"
        settings.SE1426_API_TIMEOUT = 30

        mock_resp = MagicMock()
        mock_resp.json.return_value = {"results": [], "next": None}
        mock_resp.raise_for_status.return_value = None

        with patch("httpx.Client") as mock_client_cls:
            mock_client = MagicMock()
            mock_client.__enter__ = MagicMock(return_value=mock_client)
            mock_client.__exit__ = MagicMock(return_value=False)
            mock_client.get.return_value = mock_resp
            mock_client_cls.return_value = mock_client

            registros = list(
                extrair_vinculos_se1426(data_referencia="2026-01-01")
            )

        assert registros == []
        call_kwargs = mock_client.get.call_args
        assert "data_alteracao_apos" in call_kwargs.kwargs.get("params", {})

    def test_api_paginacao_avanca_para_proxima_pagina(
        self,
        settings: Any,
    ) -> None:
        settings.SE1426_DB_SERVIDOR = ""
        settings.SE1426_API_URL = "https://api.test"
        settings.SE1426_API_TOKEN = "tok"
        settings.SE1426_API_TIMEOUT = 30

        respostas = [
            {
                "results": [{"rf": "1", "nome": "Um"}],
                "next": "pagina2",
            },
            {
                "results": [{"rf": "2", "nome": "Dois"}],
                "next": None,
            },
        ]
        iter_resp = iter(respostas)
        mock_resp = MagicMock()
        mock_resp.raise_for_status.return_value = None
        mock_resp.json.side_effect = lambda: next(iter_resp)

        with patch("httpx.Client") as mock_client_cls:
            mock_client = MagicMock()
            mock_client.__enter__ = MagicMock(return_value=mock_client)
            mock_client.__exit__ = MagicMock(return_value=False)
            mock_client.get.return_value = mock_resp
            mock_client_cls.return_value = mock_client

            registros = list(extrair_vinculos_se1426())

        assert len(registros) == 2

    def test_com_sql_server_extrai_servidores(self, settings: Any) -> None:
        settings.SE1426_DB_SERVIDOR = "srv-se"
        settings.SE1426_DB_NOME = "se1426"
        settings.SE1426_DB_USUARIO = "usr"
        settings.SE1426_DB_SENHA = "pwd"
        settings.SE1426_DB_TIMEOUT = 30

        linha = (
            "1234567",
            "Ana Lima",
            "11122233344",
            "ATIVO",
            "ana@sme.sp.gov.br",
        )
        mock_cursor = MagicMock()
        mock_cursor.description = [
            ("rf",),
            ("nome",),
            ("cpf",),
            ("situacao",),
            ("email",),
        ]
        mock_cursor.fetchmany.side_effect = [[linha], []]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        with (
            patch("pyodbc.connect", return_value=mock_conn),
            patch(_SEM_VINCULOS_SERVIDOR, return_value={}),
        ):
            registros = list(extrair_vinculos_se1426())

        assert len(registros) == 1
        assert registros[0].rf == "1234567"
        assert registros[0].situacao == "ativo"
        assert registros[0].vinculos == []
        mock_conn.close.assert_called_once()

    def test_sql_nao_aplica_filtro_de_data(self, settings: Any) -> None:
        """Confirma a ausência de filtro incremental no SE1426.

        A view v_servidor_sme_serap não expõe data de atualização —
        a extração SQL sempre traz a base completa, sem filtro por
        data (a consulta pode ter WHERE por outro motivo, ex.:
        deduplicação, mas nunca um filtro de data).
        """
        settings.SE1426_DB_SERVIDOR = "srv-se"
        settings.SE1426_DB_NOME = "se1426"
        settings.SE1426_DB_USUARIO = "usr"
        settings.SE1426_DB_SENHA = "pwd"
        settings.SE1426_DB_TIMEOUT = 30

        mock_cursor = MagicMock()
        mock_cursor.description = [("rf",)]
        mock_cursor.fetchmany.side_effect = [[]]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        with (
            patch("pyodbc.connect", return_value=mock_conn) as mock_connect,
            patch(_SEM_VINCULOS_SERVIDOR, return_value={}),
        ):
            list(extrair_vinculos_se1426(data_referencia="2026-01-01"))

        mock_connect.assert_called_once()
        consulta_executada = mock_cursor.execute.call_args[0][0]
        assert "dt_alteracao" not in consulta_executada.lower()
        assert "2026-01-01" not in consulta_executada

    def test_leitura_nao_atualiza_watermark(self, settings: Any) -> None:
        from apps.controle_etl.models import MarcaDaguaExtracao

        settings.SE1426_DB_SERVIDOR = ""
        settings.SE1426_API_URL = "https://api.test"
        settings.SE1426_API_TOKEN = "tok"
        settings.SE1426_API_TIMEOUT = 30

        payload = {
            "results": [{"rf": "9999", "nome": "Teste", "situacao": "ativo"}],
            "next": None,
        }
        mock_resp = MagicMock()
        mock_resp.json.return_value = payload
        mock_resp.raise_for_status.return_value = None

        with patch("httpx.Client") as mock_client_cls:
            mock_client = MagicMock()
            mock_client.__enter__ = MagicMock(return_value=mock_client)
            mock_client.__exit__ = MagicMock(return_value=False)
            mock_client.get.return_value = mock_resp
            mock_client_cls.return_value = mock_client

            list(extrair_vinculos_se1426())

        assert not MarcaDaguaExtracao.objects.filter(fonte="se1426").exists()

    def test_anexa_vinculos_extraidos_ao_registro_do_rf(
        self, settings: Any
    ) -> None:
        """Confirma a integração entre identidade e vínculos.

        Um vínculo extraído para um RF deve aparecer em
        ``RegistroIdentidade.vinculos`` do registro daquele mesmo RF.
        """
        settings.SE1426_DB_SERVIDOR = "srv-se"
        settings.SE1426_DB_NOME = "se1426"
        settings.SE1426_DB_USUARIO = "usr"
        settings.SE1426_DB_SENHA = "pwd"
        settings.SE1426_DB_TIMEOUT = 30

        linha = (
            "1234567",
            "Ana Lima",
            "11122233344",
            "ATIVO",
            "ana@sme.sp.gov.br",
        )
        mock_cursor = MagicMock()
        mock_cursor.description = [
            ("rf",),
            ("nome",),
            ("cpf",),
            ("situacao",),
            ("email",),
        ]
        mock_cursor.fetchmany.side_effect = [[linha], []]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        vinculo = VinculoServidor(
            tipo_vinculo="cargo_base",
            codigo_vinculo_origem="998877",
            cargo_codigo="101",
            unidade_codigo="123456",
            dre_codigo="11",
        )

        with (
            patch("pyodbc.connect", return_value=mock_conn),
            patch(
                _SEM_VINCULOS_SERVIDOR,
                return_value={"1234567": [vinculo]},
            ),
        ):
            registros = list(extrair_vinculos_se1426())

        assert len(registros) == 1
        assert registros[0].vinculos == [vinculo]

    def test_rf_sem_vinculo_recebe_lista_vazia(self, settings: Any) -> None:
        settings.SE1426_DB_SERVIDOR = "srv-se"
        settings.SE1426_DB_NOME = "se1426"
        settings.SE1426_DB_USUARIO = "usr"
        settings.SE1426_DB_SENHA = "pwd"
        settings.SE1426_DB_TIMEOUT = 30

        linha = ("7654321", "Sem Vinculo", "99988877766", "ATIVO", None)
        mock_cursor = MagicMock()
        mock_cursor.description = [
            ("rf",),
            ("nome",),
            ("cpf",),
            ("situacao",),
            ("email",),
        ]
        mock_cursor.fetchmany.side_effect = [[linha], []]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        vinculo_de_outro_rf = VinculoServidor(
            tipo_vinculo="cargo_base",
            codigo_vinculo_origem="1",
        )

        with (
            patch("pyodbc.connect", return_value=mock_conn),
            patch(
                _SEM_VINCULOS_SERVIDOR,
                return_value={"1234567": [vinculo_de_outro_rf]},
            ),
        ):
            registros = list(extrair_vinculos_se1426())

        assert registros[0].vinculos == []


@pytest.mark.django_db
class TestExtrairVinculosServidorSe1426:
    """Testes de ``_extrair_vinculos_servidor_se1426``.

    Cada chamada percorre três consultas (uma por tipo de vínculo:
    cargo base, cargo sobreposto, função/atividade), cada uma sobre o
    mesmo cursor mockado, em sequência.
    """

    def _mock_conexao(
        self, linhas_por_consulta: list[list[tuple]]
    ) -> MagicMock:
        mock_cursor = MagicMock()
        mock_cursor.description = [
            ("rf",),
            ("codigo_vinculo_origem",),
            ("cargo_codigo",),
            ("cargo_nome",),
            ("unidade_codigo",),
            ("unidade_nome",),
            ("dre_codigo",),
            ("situacao",),
        ]
        # fetchmany é chamado até esvaziar cada consulta ([] encerra);
        # uma lista de linhas por consulta, seguida de [] para cada uma.
        efeitos = []
        for linhas in linhas_por_consulta:
            efeitos.append(linhas)
            efeitos.append([])
        mock_cursor.fetchmany.side_effect = efeitos

        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        return mock_conn

    def test_extrai_um_vinculo_de_cada_tipo(self, settings: Any) -> None:
        settings.SE1426_DB_SERVIDOR = "srv-se"
        settings.SE1426_DB_NOME = "se1426"
        settings.SE1426_DB_USUARIO = "usr"
        settings.SE1426_DB_SENHA = "pwd"
        settings.SE1426_DB_TIMEOUT = 30

        linha_cargo_base = (
            "1234567",
            "381355",
            "3239",
            None,
            "019275",
            "FRANCISCO REBOLO",
            "108100",
            None,
        )
        linha_cargo_sobreposto = (
            "1234567",
            "511012",
            "109",
            None,
            "108103",
            "DIVISAO PEDAGOGICA",
            "108100",
            None,
        )
        linha_funcao_atividade = (
            "1234567",
            "381355-2-108100",
            "2",
            None,
            "108100",
            "DRE BUTANTA",
            "108100",
            None,
        )

        mock_conn = self._mock_conexao(
            [
                [linha_cargo_base],
                [linha_cargo_sobreposto],
                [linha_funcao_atividade],
            ]
        )

        with patch("pyodbc.connect", return_value=mock_conn):
            resultado = _extrair_vinculos_servidor_se1426()

        assert set(resultado.keys()) == {"1234567"}
        vinculos = resultado["1234567"]
        assert len(vinculos) == 3
        tipos = {v.tipo_vinculo for v in vinculos}
        assert tipos == {"cargo_base", "cargo_sobreposto", "funcao_atividade"}
        mock_conn.close.assert_called_once()

    def test_agrupa_multiplos_vinculos_do_mesmo_rf(
        self, settings: Any
    ) -> None:
        settings.SE1426_DB_SERVIDOR = "srv-se"
        settings.SE1426_DB_NOME = "se1426"
        settings.SE1426_DB_USUARIO = "usr"
        settings.SE1426_DB_SENHA = "pwd"
        settings.SE1426_DB_TIMEOUT = 30

        linha_1 = (
            "1234567",
            "381355",
            "3239",
            None,
            "019275",
            "UE 1",
            "108100",
            None,
        )
        linha_2 = (
            "1234567",
            "511012",
            "3352",
            None,
            "108202",
            "UE 2",
            "108200",
            None,
        )

        mock_conn = self._mock_conexao([[linha_1, linha_2], [], []])

        with patch("pyodbc.connect", return_value=mock_conn):
            resultado = _extrair_vinculos_servidor_se1426()

        assert len(resultado["1234567"]) == 2
        codigos = {v.codigo_vinculo_origem for v in resultado["1234567"]}
        assert codigos == {"381355", "511012"}

    def test_linha_sem_rf_e_ignorada(self, settings: Any) -> None:
        settings.SE1426_DB_SERVIDOR = "srv-se"
        settings.SE1426_DB_NOME = "se1426"
        settings.SE1426_DB_USUARIO = "usr"
        settings.SE1426_DB_SENHA = "pwd"
        settings.SE1426_DB_TIMEOUT = 30

        linha_sem_rf = (
            None,
            "381355",
            "3239",
            None,
            "019275",
            "UE 1",
            "108100",
            None,
        )

        mock_conn = self._mock_conexao([[linha_sem_rf], [], []])

        with patch("pyodbc.connect", return_value=mock_conn):
            resultado = _extrair_vinculos_servidor_se1426()

        assert resultado == {}

    def test_fecha_conexao_mesmo_sem_vinculos(self, settings: Any) -> None:
        settings.SE1426_DB_SERVIDOR = "srv-se"
        settings.SE1426_DB_NOME = "se1426"
        settings.SE1426_DB_USUARIO = "usr"
        settings.SE1426_DB_SENHA = "pwd"
        settings.SE1426_DB_TIMEOUT = 30

        mock_conn = self._mock_conexao([[], [], []])

        with patch("pyodbc.connect", return_value=mock_conn):
            resultado = _extrair_vinculos_servidor_se1426()

        assert resultado == {}
        mock_conn.close.assert_called_once()


# ---------------------------------------------------------------------------
# extrair_coresso
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestExtrairCoresso:
    def test_sem_configuracao_retorna_lista_vazia(self, settings: Any) -> None:
        settings.CORESSO_DB_SERVIDOR = ""
        settings.CORESSO_API_URL = ""
        registros = list(extrair_coresso())
        assert registros == []

    def test_com_api_retorna_registros(self, settings: Any) -> None:
        settings.CORESSO_DB_SERVIDOR = ""
        settings.CORESSO_API_URL = "https://coresso.test"
        settings.CORESSO_API_TOKEN = "tok"
        settings.CORESSO_DB_TIMEOUT = 30

        payload = {
            "results": [
                {
                    "cpf": "98765432100",
                    "nome": "Maria Santos",
                    "email": "maria@edu.sp.gov.br",
                    "situacao": "1",
                }
            ],
            "next": None,
        }
        mock_resp = MagicMock()
        mock_resp.json.return_value = payload
        mock_resp.raise_for_status.return_value = None

        with patch("httpx.Client") as mock_client_cls:
            mock_client = MagicMock()
            mock_client.__enter__ = MagicMock(return_value=mock_client)
            mock_client.__exit__ = MagicMock(return_value=False)
            mock_client.get.return_value = mock_resp
            mock_client_cls.return_value = mock_client

            registros = list(extrair_coresso())

        assert len(registros) == 1
        assert registros[0].situacao == "ativo"
        assert registros[0].tipo_acesso == "legado-coresso"

    def test_situacao_inativo_quando_valor_diferente_de_1(
        self,
        settings: Any,
    ) -> None:
        settings.CORESSO_DB_SERVIDOR = ""
        settings.CORESSO_API_URL = "https://coresso.test"
        settings.CORESSO_API_TOKEN = "tok"
        settings.CORESSO_DB_TIMEOUT = 30

        payload = {
            "results": [{"cpf": "11111111111", "situacao": "0"}],
            "next": None,
        }
        mock_resp = MagicMock()
        mock_resp.json.return_value = payload
        mock_resp.raise_for_status.return_value = None

        with patch("httpx.Client") as mock_client_cls:
            mock_client = MagicMock()
            mock_client.__enter__ = MagicMock(return_value=mock_client)
            mock_client.__exit__ = MagicMock(return_value=False)
            mock_client.get.return_value = mock_resp
            mock_client_cls.return_value = mock_client

            registros = list(extrair_coresso())

        assert registros[0].situacao == "inativo"

    def test_api_paginacao_para_quando_sem_next(
        self,
        settings: Any,
    ) -> None:
        settings.CORESSO_DB_SERVIDOR = ""
        settings.CORESSO_API_URL = "https://coresso.test"
        settings.CORESSO_API_TOKEN = "tok"
        settings.CORESSO_DB_TIMEOUT = 30

        respostas = [
            {
                "results": [{"cpf": "11111111111", "situacao": "1"}],
                "next": "pagina2",
            },
            {
                "results": [{"cpf": "22222222222", "situacao": "1"}],
                "next": None,
            },
        ]
        iter_resp = iter(respostas)

        mock_resp = MagicMock()
        mock_resp.raise_for_status.return_value = None
        mock_resp.json.side_effect = lambda: next(iter_resp)

        with patch("httpx.Client") as mock_client_cls:
            mock_client = MagicMock()
            mock_client.__enter__ = MagicMock(return_value=mock_client)
            mock_client.__exit__ = MagicMock(return_value=False)
            mock_client.get.return_value = mock_resp
            mock_client_cls.return_value = mock_client

            registros = list(extrair_coresso())

        assert len(registros) == 2

    def test_api_erro_interrompe_paginacao(self, settings: Any) -> None:
        settings.CORESSO_DB_SERVIDOR = ""
        settings.CORESSO_API_URL = "https://coresso.test"
        settings.CORESSO_API_TOKEN = "tok"
        settings.CORESSO_DB_TIMEOUT = 30

        with patch("httpx.Client") as mock_client_cls:
            mock_client = MagicMock()
            mock_client.__enter__ = MagicMock(return_value=mock_client)
            mock_client.__exit__ = MagicMock(return_value=False)
            mock_client.get.side_effect = Exception("falha de rede")
            mock_client_cls.return_value = mock_client

            with pytest.raises(Exception, match="falha de rede"):
                list(extrair_coresso())

    def test_data_referencia_repassada_para_api(self, settings: Any) -> None:
        settings.CORESSO_DB_SERVIDOR = ""
        settings.CORESSO_API_URL = "https://coresso.test"
        settings.CORESSO_API_TOKEN = "tok"
        settings.CORESSO_DB_TIMEOUT = 30

        mock_resp = MagicMock()
        mock_resp.json.return_value = {"results": [], "next": None}
        mock_resp.raise_for_status.return_value = None

        with patch("httpx.Client") as mock_client_cls:
            mock_client = MagicMock()
            mock_client.__enter__ = MagicMock(return_value=mock_client)
            mock_client.__exit__ = MagicMock(return_value=False)
            mock_client.get.return_value = mock_resp
            mock_client_cls.return_value = mock_client

            list(extrair_coresso(data_referencia="2026-01-01"))

        call_kwargs = mock_client.get.call_args
        assert "data_alteracao_apos" in call_kwargs.kwargs.get("params", {})

    def test_com_sql_server_extrai_terceiros(self, settings: Any) -> None:
        settings.CORESSO_DB_SERVIDOR = "srv-core"
        settings.CORESSO_DB_NOME = "CoreSSO"
        settings.CORESSO_DB_USUARIO = "usr"
        settings.CORESSO_DB_SENHA = "pwd"
        settings.CORESSO_DB_TIMEOUT = 30

        linha = (
            "joao.silva",
            "12345678901",
            "João Silva",
            "joao@sme.sp.gov.br",
            "1",
            None,
        )
        mock_cursor = MagicMock()
        mock_cursor.description = [
            ("login",),
            ("cpf",),
            ("nome",),
            ("email",),
            ("situacao",),
            ("dt_atualizacao",),
        ]
        mock_cursor.fetchmany.side_effect = [[linha], []]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        with patch("pyodbc.connect", return_value=mock_conn):
            registros = list(extrair_coresso())

        assert len(registros) == 1
        assert registros[0].situacao == "ativo"
        assert registros[0].tipo_acesso == "legado-coresso"
        mock_conn.close.assert_called_once()

    def test_sql_aplica_filtro_de_data_quando_ha_watermark(
        self,
        settings: Any,
    ) -> None:
        settings.CORESSO_DB_SERVIDOR = "srv-core"
        settings.CORESSO_DB_NOME = "CoreSSO"
        settings.CORESSO_DB_USUARIO = "usr"
        settings.CORESSO_DB_SENHA = "pwd"
        settings.CORESSO_DB_TIMEOUT = 30

        mock_cursor = MagicMock()
        mock_cursor.description = [("login",)]
        mock_cursor.fetchmany.side_effect = [[]]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        with patch("pyodbc.connect", return_value=mock_conn):
            list(extrair_coresso(data_referencia="2026-01-01"))

        consulta_executada = mock_cursor.execute.call_args[0][0]
        assert "WHERE" in consulta_executada


class TestExtrairCoressoPorIdentificadores:
    def _mock_conn(self, linhas: list[tuple]) -> MagicMock:
        mock_cursor = MagicMock()
        mock_cursor.description = [
            ("login",),
            ("cpf",),
            ("nome",),
            ("email",),
            ("situacao",),
            ("dt_atualizacao",),
        ]
        mock_cursor.fetchmany.side_effect = [linhas, []]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        return mock_conn

    def test_busca_por_lista_de_cpfs(self, settings: Any) -> None:
        settings.CORESSO_DB_SERVIDOR = "srv-core"
        settings.CORESSO_DB_NOME = "CoreSSO"
        settings.CORESSO_DB_USUARIO = "usr"
        settings.CORESSO_DB_SENHA = "pwd"
        settings.CORESSO_DB_TIMEOUT = 30

        linha = (
            "joao.silva",
            "12345678901",
            "João Silva",
            "joao@sme.sp.gov.br",
            "1",
            None,
        )
        mock_conn = self._mock_conn([linha])

        with patch("pyodbc.connect", return_value=mock_conn):
            registros = list(
                _extrair_coresso_por_identificadores(["12345678901"])
            )

        assert len(registros) == 1
        assert registros[0].cpf == "12345678901"
        assert registros[0].situacao == "ativo"

    def test_query_filtra_por_cpf_e_login(self, settings: Any) -> None:
        settings.CORESSO_DB_SERVIDOR = "srv-core"
        settings.CORESSO_DB_NOME = "CoreSSO"
        settings.CORESSO_DB_USUARIO = "usr"
        settings.CORESSO_DB_SENHA = "pwd"
        settings.CORESSO_DB_TIMEOUT = 30

        mock_conn = self._mock_conn([])

        with patch("pyodbc.connect", return_value=mock_conn):
            list(_extrair_coresso_por_identificadores(["12345678901"]))

        consulta = mock_conn.cursor.return_value.execute.call_args[0][0]
        assert "doc.psd_numero IN ('12345678901')" in consulta
        assert "u.usu_login IN ('12345678901')" in consulta

    def test_lista_vazia_nao_consulta_banco(self, settings: Any) -> None:
        settings.CORESSO_DB_SERVIDOR = "srv-core"

        with patch("pyodbc.connect") as mock_connect:
            registros = list(_extrair_coresso_por_identificadores([]))

        assert registros == []
        mock_connect.assert_not_called()

    def test_identificadores_vazios_sao_filtrados(self, settings: Any) -> None:
        """None/"" na lista não geram sublote vazio nem query inválida."""
        settings.CORESSO_DB_SERVIDOR = "srv-core"

        with patch("pyodbc.connect") as mock_connect:
            registros = list(
                _extrair_coresso_por_identificadores(["", None, ""])
            )

        assert registros == []
        mock_connect.assert_not_called()

    def test_sublota_em_grupos_de_200(self, settings: Any) -> None:
        """Mais de 200 identificadores disparam mais de uma consulta SQL."""
        settings.CORESSO_DB_SERVIDOR = "srv-core"
        settings.CORESSO_DB_NOME = "CoreSSO"
        settings.CORESSO_DB_USUARIO = "usr"
        settings.CORESSO_DB_SENHA = "pwd"
        settings.CORESSO_DB_TIMEOUT = 30

        identificadores = [str(n).zfill(11) for n in range(250)]
        mock_conn = self._mock_conn([])
        # fetchmany precisa retornar [] pra cada uma das 2 chamadas
        mock_conn.cursor.return_value.fetchmany.side_effect = [[], [], [], []]

        with patch("pyodbc.connect", return_value=mock_conn):
            list(_extrair_coresso_por_identificadores(identificadores))

        assert mock_conn.cursor.return_value.execute.call_count == 2

    def test_escapa_aspas_simples_no_identificador(
        self, settings: Any
    ) -> None:
        settings.CORESSO_DB_SERVIDOR = "srv-core"
        settings.CORESSO_DB_NOME = "CoreSSO"
        settings.CORESSO_DB_USUARIO = "usr"
        settings.CORESSO_DB_SENHA = "pwd"
        settings.CORESSO_DB_TIMEOUT = 30

        mock_conn = self._mock_conn([])

        with patch("pyodbc.connect", return_value=mock_conn):
            list(_extrair_coresso_por_identificadores(["o'brien"]))

        consulta = mock_conn.cursor.return_value.execute.call_args[0][0]
        assert "o''brien" in consulta


# ---------------------------------------------------------------------------
# extrair_eol_alunos
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestExtrairEolAlunos:
    def test_sem_configuracao_retorna_lista_vazia(self, settings: Any) -> None:
        settings.EOL_DB_STRING_CONEXAO = ""
        settings.SE1426_DB_SERVIDOR = ""
        registros = list(extrair_eol_alunos())
        assert registros == []

    def test_com_sql_server_extrai_alunos(self, settings: Any) -> None:
        settings.EOL_DB_STRING_CONEXAO = ""
        settings.SE1426_DB_SERVIDOR = "srv-eol"
        settings.SE1426_DB_USUARIO = "usr"
        settings.SE1426_DB_SENHA = "pwd"
        settings.SE1426_DB_TIMEOUT = 60

        linha_aluno = (
            "MAT001",
            "Pedro Souza",
            "33344455566",
            "ativo",
            "EE001",
            "5A",
            "UE001",
            "DRE01",
        )
        mock_cursor = MagicMock()
        mock_cursor.description = [
            ("matricula",),
            ("nome",),
            ("cpf",),
            ("situacao",),
            ("cod_escola",),
            ("turma",),
            ("cod_ue",),
            ("cod_dre",),
        ]
        mock_cursor.fetchmany.side_effect = [[linha_aluno], []]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        with patch("pyodbc.connect", return_value=mock_conn):
            registros = list(extrair_eol_alunos())

        assert len(registros) == 1
        assert registros[0].tipo == "aluno"
        assert registros[0].matricula == "MAT001"

    def test_data_referencia_nao_aplica_filtro_de_data(
        self,
        settings: Any,
    ) -> None:
        """Confirma a ausência de filtro incremental no EOL_DB.

        As tabelas aluno/v_matricula_cotic/matricula_turma_escola não
        expõem data de atualização utilizável — a extração SQL sempre
        traz a base completa, sem filtro incremental (ver
        apps/extracao/tasks.py:_extrair_eol_alunos_sql).
        """
        settings.EOL_DB_STRING_CONEXAO = ""
        settings.SE1426_DB_SERVIDOR = "srv-eol"
        settings.SE1426_DB_USUARIO = "usr"
        settings.SE1426_DB_SENHA = "pwd"
        settings.SE1426_DB_TIMEOUT = 60

        mock_cursor = MagicMock()
        mock_cursor.description = [("matricula",)]
        mock_cursor.fetchmany.side_effect = [[]]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        with patch("pyodbc.connect", return_value=mock_conn):
            list(extrair_eol_alunos(data_referencia="2026-01-01"))

        consulta_executada = mock_cursor.execute.call_args[0][0]
        assert "WHERE" not in consulta_executada

    def test_etl_lote_maximo_interrompe_extracao(self, settings: Any) -> None:
        settings.EOL_DB_STRING_CONEXAO = ""
        settings.SE1426_DB_SERVIDOR = "srv-eol"
        settings.SE1426_DB_USUARIO = "usr"
        settings.SE1426_DB_SENHA = "pwd"
        settings.SE1426_DB_TIMEOUT = 60
        settings.ETL_CHUNK_SIZE = 2
        settings.ETL_LOTE_MAXIMO = 3

        linhas = [
            (
                f"MAT{n:03d}",
                f"Aluno {n}",
                "33344455566",
                "ativo",
                "EE001",
                "5A",
                "UE001",
                "DRE01",
                None,
            )
            for n in range(10)
        ]
        mock_cursor = MagicMock()
        mock_cursor.description = [
            ("matricula",),
            ("nome",),
            ("cpf",),
            ("situacao",),
            ("cod_escola",),
            ("turma",),
            ("cod_ue",),
            ("cod_dre",),
            ("dt_atualizacao",),
        ]
        mock_cursor.fetchmany.side_effect = [
            linhas[0:2],
            linhas[2:4],
            linhas[4:6],
            [],
        ]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        with patch("pyodbc.connect", return_value=mock_conn):
            registros = list(extrair_eol_alunos())

        assert len(registros) == 3
        mock_conn.close.assert_called_once()


# ---------------------------------------------------------------------------
# buscar_grupos_coresso_por_login
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestBuscarGruposCoresso:
    def test_sem_login_retorna_lista_vazia(self, settings: Any) -> None:
        settings.CORESSO_DB_SERVIDOR = "srv"
        assert buscar_grupos_coresso_por_login("") == []

    def test_sem_servidor_retorna_lista_vazia(self, settings: Any) -> None:
        settings.CORESSO_DB_SERVIDOR = ""
        assert buscar_grupos_coresso_por_login("1234567") == []

    def test_retorna_grupos(self, settings: Any) -> None:
        settings.CORESSO_DB_SERVIDOR = "srv"
        settings.CORESSO_DB_NOME = "CoreSSO"
        settings.CORESSO_DB_USUARIO = "usr"
        settings.CORESSO_DB_SENHA = "pwd"
        settings.CORESSO_DB_TIMEOUT = 30

        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = [
            (1, "Professores"),
            (2, "Diretores"),
        ]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        with patch("pyodbc.connect", return_value=mock_conn):
            grupos = buscar_grupos_coresso_por_login("1234567")

        assert len(grupos) == 2
        assert grupos[0]["gru_id"] == 1
        assert grupos[1]["nome"] == "Diretores"

    def test_erro_de_conexao_retorna_lista_vazia(self, settings: Any) -> None:
        settings.CORESSO_DB_SERVIDOR = "srv"
        settings.CORESSO_DB_NOME = "CoreSSO"
        settings.CORESSO_DB_USUARIO = "usr"
        settings.CORESSO_DB_SENHA = "pwd"
        settings.CORESSO_DB_TIMEOUT = 30

        with patch("pyodbc.connect", side_effect=Exception("conn error")):
            grupos = buscar_grupos_coresso_por_login("1234567")

        assert grupos == []


# ---------------------------------------------------------------------------
# extrair_sistemas_coresso
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestExtrairSistemasCoresso:
    def test_sem_servidor_retorna_zero(self, settings: Any) -> None:
        settings.CORESSO_DB_SERVIDOR = ""
        total = extrair_sistemas_coresso()
        assert total == 0

    def test_persiste_sistemas(self, settings: Any) -> None:
        from apps.staging.models import SistemaStaging

        settings.CORESSO_DB_SERVIDOR = "srv"
        settings.CORESSO_DB_NOME = "CoreSSO"
        settings.CORESSO_DB_USUARIO = "usr"
        settings.CORESSO_DB_SENHA = "pwd"
        settings.CORESSO_DB_TIMEOUT = 30

        linha = (
            42,
            "Sistema Escolar",
            "Desc",
            "oauth2",
            "http://integracao",
            "http://logout",
            1,
        )
        mock_cursor = MagicMock()
        mock_cursor.description = [
            ("sis_id",),
            ("sis_nome",),
            ("sis_descricao",),
            ("sis_tipoAutenticacao",),
            ("sis_urlIntegracao",),
            ("sis_caminhoLogout",),
            ("sis_situacao",),
        ]
        mock_cursor.fetchall.return_value = [linha]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        with patch("pyodbc.connect", return_value=mock_conn):
            total = extrair_sistemas_coresso()

        assert total == 1
        sistema = SistemaStaging.objects.get(coresso_sis_id=42)
        assert sistema.nome == "Sistema Escolar"
        assert sistema.url_callback == "http://integracao"
        assert sistema.url_logout == "http://logout"

    def test_aplica_filtro_de_exclusao_quando_configurado(
        self,
        settings: Any,
    ) -> None:
        settings.CORESSO_DB_SERVIDOR = "srv"
        settings.CORESSO_DB_NOME = "CoreSSO"
        settings.CORESSO_DB_USUARIO = "usr"
        settings.CORESSO_DB_SENHA = "pwd"
        settings.CORESSO_DB_TIMEOUT = 30
        settings.CORESSO_EXCLUDE_SISTEMA_IDS = [174]

        mock_cursor = MagicMock()
        mock_cursor.description = [
            ("sis_id",),
            ("sis_nome",),
            ("sis_descricao",),
            ("sis_tipoAutenticacao",),
            ("sis_urlIntegracao",),
            ("sis_caminhoLogout",),
            ("sis_situacao",),
        ]
        mock_cursor.fetchall.return_value = []
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        with patch("pyodbc.connect", return_value=mock_conn):
            extrair_sistemas_coresso()

        consulta_executada = mock_cursor.execute.call_args[0][0]
        assert "WHERE sis_id NOT IN (174)" in consulta_executada

    def test_sem_filtro_quando_lista_de_exclusao_vazia(
        self,
        settings: Any,
    ) -> None:
        settings.CORESSO_DB_SERVIDOR = "srv"
        settings.CORESSO_DB_NOME = "CoreSSO"
        settings.CORESSO_DB_USUARIO = "usr"
        settings.CORESSO_DB_SENHA = "pwd"
        settings.CORESSO_DB_TIMEOUT = 30
        settings.CORESSO_EXCLUDE_SISTEMA_IDS = []

        mock_cursor = MagicMock()
        mock_cursor.description = [
            ("sis_id",),
            ("sis_nome",),
            ("sis_descricao",),
            ("sis_tipoAutenticacao",),
            ("sis_urlIntegracao",),
            ("sis_caminhoLogout",),
            ("sis_situacao",),
        ]
        mock_cursor.fetchall.return_value = []
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        with patch("pyodbc.connect", return_value=mock_conn):
            extrair_sistemas_coresso()

        consulta_executada = mock_cursor.execute.call_args[0][0]
        assert "WHERE" not in consulta_executada


# ---------------------------------------------------------------------------
# extrair_perfis_coresso
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestExtrairPerfisCoresso:
    def test_sem_servidor_retorna_zero(self, settings: Any) -> None:
        settings.CORESSO_DB_SERVIDOR = ""
        total = extrair_perfis_coresso()
        assert total == 0

    def test_persiste_perfis(self, settings: Any) -> None:
        from apps.staging.models import PerfilCoressoStaging

        settings.CORESSO_DB_SERVIDOR = "srv"
        settings.CORESSO_DB_NOME = "CoreSSO"
        settings.CORESSO_DB_USUARIO = "usr"
        settings.CORESSO_DB_SENHA = "pwd"
        settings.CORESSO_DB_TIMEOUT = 30

        linha = (101, "Professores", 42, 1, 1)
        mock_cursor = MagicMock()
        mock_cursor.description = [
            ("gru_id",),
            ("gru_nome",),
            ("sis_id",),
            ("vis_id",),
            ("gru_situacao",),
        ]
        mock_cursor.fetchall.return_value = [linha]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        with patch("pyodbc.connect", return_value=mock_conn):
            total = extrair_perfis_coresso()

        assert total == 1
        perfil = PerfilCoressoStaging.objects.get(coresso_gru_id="101")
        assert perfil.nome == "Professores"

    def test_aplica_filtro_de_exclusao_quando_configurado(
        self,
        settings: Any,
    ) -> None:
        settings.CORESSO_DB_SERVIDOR = "srv"
        settings.CORESSO_DB_NOME = "CoreSSO"
        settings.CORESSO_DB_USUARIO = "usr"
        settings.CORESSO_DB_SENHA = "pwd"
        settings.CORESSO_DB_TIMEOUT = 30
        settings.CORESSO_EXCLUDE_SISTEMA_IDS = [174]

        mock_cursor = MagicMock()
        mock_cursor.description = [
            ("gru_id",),
            ("gru_nome",),
            ("sis_id",),
            ("vis_id",),
            ("gru_situacao",),
        ]
        mock_cursor.fetchall.return_value = []
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        with patch("pyodbc.connect", return_value=mock_conn):
            extrair_perfis_coresso()

        consulta_executada = mock_cursor.execute.call_args[0][0]
        assert "WHERE sis_id NOT IN (174)" in consulta_executada


# ---------------------------------------------------------------------------
# _slugificar_role
# ---------------------------------------------------------------------------


class TestSlugificarRole:
    def test_nome_simples(self) -> None:
        assert _slugificar_role("Professores") == "Professores"

    def test_remove_acentos(self) -> None:
        slug = _slugificar_role("Direção")
        assert "ã" not in slug
        assert "o" in slug.lower()

    def test_substitui_espacos_por_underscore(self) -> None:
        assert _slugificar_role("Coord Pedagogico") == "Coord_Pedagogico"

    def test_string_vazia_retorna_fallback(self) -> None:
        assert _slugificar_role("") == "perfil_sem_nome"

    def test_caracteres_especiais(self) -> None:
        slug = _slugificar_role("Aux. Técnico (Educ.)")
        assert "(" not in slug
        assert "." not in slug


# ------------------------------------------------------------------
# extrair_vinculos_usuario_grupo_coresso
# ------------------------------------------------------------------


class TestExtrairVinculosUsuarioGrupoCoresso:
    def test_sem_servidor_retorna_vazio(self, settings: Any) -> None:
        settings.CORESSO_DB_SERVIDOR = ""
        resultado = list(extrair_vinculos_usuario_grupo_coresso())
        assert resultado == []

    def test_retorna_vinculos_em_streaming(self, settings: Any) -> None:
        settings.CORESSO_DB_SERVIDOR = "srv"
        settings.CORESSO_DB_NOME = "CoreSSO"
        settings.CORESSO_DB_USUARIO = "usr"
        settings.CORESSO_DB_SENHA = "pwd"
        settings.CORESSO_DB_TIMEOUT = 30
        settings.CORESSO_EXCLUDE_SISTEMA_IDS = []
        settings.ETL_CHUNK_SIZE = 500
        settings.ETL_LOTE_MAXIMO = 0

        linhas = [
            ("6913261", "11972201867", "gru-a", "ASCOM", 1008),
            ("6605656", "15143960843", "gru-b", "COPED", 1008),
        ]
        mock_cursor = MagicMock()
        mock_cursor.description = [
            ("login",),
            ("cpf",),
            ("gru_id",),
            ("gru_nome",),
            ("sis_id",),
        ]
        mock_cursor.fetchmany.side_effect = [linhas, []]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        with patch("pyodbc.connect", return_value=mock_conn):
            resultado = list(extrair_vinculos_usuario_grupo_coresso())

        assert len(resultado) == 2
        assert resultado[0]["login"] == "6913261"
        assert resultado[0]["sis_id"] == 1008
        assert resultado[1]["gru_nome"] == "COPED"

    def test_aplica_filtro_de_exclusao(self, settings: Any) -> None:
        settings.CORESSO_DB_SERVIDOR = "srv"
        settings.CORESSO_DB_NOME = "CoreSSO"
        settings.CORESSO_DB_USUARIO = "usr"
        settings.CORESSO_DB_SENHA = "pwd"
        settings.CORESSO_DB_TIMEOUT = 30
        settings.CORESSO_EXCLUDE_SISTEMA_IDS = [174]
        settings.ETL_CHUNK_SIZE = 500
        settings.ETL_LOTE_MAXIMO = 0

        mock_cursor = MagicMock()
        mock_cursor.description = [
            ("login",),
            ("cpf",),
            ("gru_id",),
            ("gru_nome",),
            ("sis_id",),
        ]
        mock_cursor.fetchmany.return_value = []
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        with patch("pyodbc.connect", return_value=mock_conn):
            list(extrair_vinculos_usuario_grupo_coresso())

        consulta = mock_cursor.execute.call_args[0][0]
        assert "sis_id NOT IN" in consulta
        assert "174" in consulta

    def test_usa_subquery_para_tdo_id_cpf(self, settings: Any) -> None:
        settings.CORESSO_DB_SERVIDOR = "srv"
        settings.CORESSO_DB_NOME = "CoreSSO"
        settings.CORESSO_DB_USUARIO = "usr"
        settings.CORESSO_DB_SENHA = "pwd"
        settings.CORESSO_DB_TIMEOUT = 30
        settings.CORESSO_EXCLUDE_SISTEMA_IDS = []
        settings.ETL_CHUNK_SIZE = 500
        settings.ETL_LOTE_MAXIMO = 0

        mock_cursor = MagicMock()
        mock_cursor.description = [
            ("login",),
            ("cpf",),
            ("gru_id",),
            ("gru_nome",),
            ("sis_id",),
        ]
        mock_cursor.fetchmany.return_value = []
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        with patch("pyodbc.connect", return_value=mock_conn):
            list(extrair_vinculos_usuario_grupo_coresso())

        consulta = mock_cursor.execute.call_args[0][0]
        assert "SYS_TipoDocumentacao" in consulta
        assert "CPF" in consulta

    def test_respeita_lote_maximo(self, settings: Any) -> None:
        settings.CORESSO_DB_SERVIDOR = "srv"
        settings.CORESSO_DB_NOME = "CoreSSO"
        settings.CORESSO_DB_USUARIO = "usr"
        settings.CORESSO_DB_SENHA = "pwd"
        settings.CORESSO_DB_TIMEOUT = 30
        settings.CORESSO_EXCLUDE_SISTEMA_IDS = []
        settings.ETL_CHUNK_SIZE = 500
        settings.ETL_LOTE_MAXIMO = 1

        linhas = [
            ("u1", "111", "g1", "A", 1),
            ("u2", "222", "g2", "B", 2),
            ("u3", "333", "g3", "C", 3),
        ]
        mock_cursor = MagicMock()
        mock_cursor.description = [
            ("login",),
            ("cpf",),
            ("gru_id",),
            ("gru_nome",),
            ("sis_id",),
        ]
        mock_cursor.fetchmany.side_effect = [linhas, []]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        with patch("pyodbc.connect", return_value=mock_conn):
            resultado = list(extrair_vinculos_usuario_grupo_coresso())

        assert len(resultado) == 1
        assert resultado[0]["login"] == "u1"


# ------------------------------------------------------------------
# _montar_resultado_usuario
# ------------------------------------------------------------------


class TestMontarResultadoUsuario:
    def test_monta_resultado_basico(self) -> None:
        rows = [
            (
                "7777777",
                "11122233344",
                "Joao",
                "j@sme",
                1,
                "g1",
                "Admin",
                42,
                "SGP",
                _ID_CORESSO,
            ),
        ]
        r = _montar_resultado_usuario(rows)
        assert r["login"] == "7777777"
        assert r["cpf"] == "11122233344"
        assert r["nome"] == "Joao"
        assert r["situacao"] == "ativo"
        assert r["id_coresso"] == _ID_CORESSO
        assert 42 in r["sistemas"]
        assert r["sistemas"][42]["grupos"][0]["nome"] == "Admin"
        assert r["id_coresso"] == _ID_CORESSO

    def test_usuario_sem_sistema(self) -> None:
        rows = [
            (
                "rf1", "", "Nome", "e@x", 1,
                None, None, None, None, _ID_CORESSO,
            ),
        ]
        r = _montar_resultado_usuario(rows)
        assert r["sistemas"] == {}
        assert r["id_coresso"] == _ID_CORESSO

    def test_agrupa_por_sistema(self) -> None:
        rows = [
            ("rf", "cpf", "N", "e", 1, "g1", "Admin",
            10, "SGP", _ID_CORESSO),
            ("rf", "cpf", "N", "e", 1, "g2", "Editor",
            10, "SGP", _ID_CORESSO),
            ("rf", "cpf", "N", "e", 1, "g3", "Viewer",
            20, "PTRF", _ID_CORESSO),
        ]
        r = _montar_resultado_usuario(rows)
        assert len(r["sistemas"]) == 2
        assert len(r["sistemas"][10]["grupos"]) == 2
        assert len(r["sistemas"][20]["grupos"]) == 1
        assert r["id_coresso"] == _ID_CORESSO


# ------------------------------------------------------------------
# buscar_dados_usuario_coresso
# ------------------------------------------------------------------


class TestBuscarDadosUsuarioCoresso:
    def test_sem_servidor_retorna_none(self, settings: Any) -> None:
        settings.CORESSO_DB_SERVIDOR = ""
        assert buscar_dados_usuario_coresso("123") is None

    def test_retorna_dados_por_rf(self, settings: Any) -> None:
        settings.CORESSO_DB_SERVIDOR = "srv"
        settings.CORESSO_DB_NOME = "CoreSSO"
        settings.CORESSO_DB_USUARIO = "usr"
        settings.CORESSO_DB_SENHA = "pwd"
        settings.CORESSO_DB_TIMEOUT = 30

        rows = [
            (
                "7777777",
                "11122233344",
                "Joao Silva",
                "j@sme",
                1,
                "g1",
                "Admin",
                42,
                "SGP",
                _ID_CORESSO,
            ),
        ]
        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = rows
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        with patch("pyodbc.connect", return_value=mock_conn):
            r = buscar_dados_usuario_coresso("7777777")

        assert r is not None
        assert r["login"] == "7777777"
        assert r["cpf"] == "11122233344"
        assert 42 in r["sistemas"]
        assert r["id_coresso"] == _ID_CORESSO

    def test_nao_encontrado_retorna_none(self, settings: Any) -> None:
        settings.CORESSO_DB_SERVIDOR = "srv"
        settings.CORESSO_DB_NOME = "CoreSSO"
        settings.CORESSO_DB_USUARIO = "usr"
        settings.CORESSO_DB_SENHA = "pwd"
        settings.CORESSO_DB_TIMEOUT = 30

        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = []
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        with patch("pyodbc.connect", return_value=mock_conn):
            r = buscar_dados_usuario_coresso("inexistente")

        assert r is None


    @pytest.mark.parametrize(
        "id_coresso",
        [None, _ID_CORESSO],
    )
    def test_complementa_email_do_se1426(
        self,
        settings: Any,
        id_coresso: str | None,
    ) -> None:
        settings.CORESSO_DB_SERVIDOR = "srv"
        settings.CORESSO_DB_NOME = "CoreSSO"
        settings.CORESSO_DB_USUARIO = "usr"
        settings.CORESSO_DB_SENHA = "pwd"
        settings.CORESSO_DB_TIMEOUT = 30
        settings.SE1426_DB_SERVIDOR = "srv2"
        settings.SE1426_DB_NOME = "se1426"
        settings.SE1426_DB_USUARIO = "usr2"
        settings.SE1426_DB_SENHA = "pwd2"
        settings.SE1426_DB_TIMEOUT = 30

        rows_coresso = [
            (
                "7777777", "", "Joao", "", 1,
                "g1", "Admin", 42, "SGP", id_coresso,
            ),
        ]
        mock_cursor_coresso = MagicMock()
        mock_cursor_coresso.fetchall.return_value = rows_coresso
        mock_conn_coresso = MagicMock()
        mock_conn_coresso.cursor.return_value = mock_cursor_coresso

        mock_cursor_se = MagicMock()
        mock_cursor_se.fetchone.return_value = (
            "7777777",
            "Joao Silva",
            "11122233344",
            "joao@sme.sp",
        )
        mock_conn_se = MagicMock()
        mock_conn_se.cursor.return_value = mock_cursor_se

        def connect_side(cs: str, **kw: Any) -> MagicMock:
            if "CoreSSO" in cs:
                return mock_conn_coresso
            return mock_conn_se

        with patch("pyodbc.connect", side_effect=connect_side):
            r = buscar_dados_usuario_coresso("7777777")

        assert r is not None
        assert r["email"] == "joao@sme.sp"
        assert r["cpf"] == "11122233344"
        assert r["id_coresso"] == id_coresso

        mock_cursor_coresso.fetchall.assert_called_once_with()
        mock_cursor_se.fetchone.assert_called_once_with()


class TestBuscarPermissoesUsuarioCoresso:
    """Testes de buscar_permissoes_usuario_coresso."""

    def test_sem_servidor_retorna_lista_vazia(self, settings: Any) -> None:
        """Verifica que retorna vazio sem CORESSO_DB_SERVIDOR configurado."""
        settings.CORESSO_DB_SERVIDOR = ""
        assert buscar_permissoes_usuario_coresso(["g1"]) == []

    def test_sem_gru_ids_retorna_lista_vazia_sem_conectar(
        self, settings: Any
    ) -> None:
        """Verifica que não conecta ao banco se não houver grupos."""
        settings.CORESSO_DB_SERVIDOR = "srv"
        with patch("pyodbc.connect") as mock_connect:
            assert buscar_permissoes_usuario_coresso([]) == []
        mock_connect.assert_not_called()

    def test_retorna_permissoes_por_modulo(self, settings: Any) -> None:
        """Verifica que a query retorna as permissões por módulo."""
        settings.CORESSO_DB_SERVIDOR = "srv"
        settings.CORESSO_DB_NOME = "CoreSSO"
        settings.CORESSO_DB_USUARIO = "usr"
        settings.CORESSO_DB_SENHA = "pwd"
        settings.CORESSO_DB_TIMEOUT = 30

        colunas = [
            "sis_id",
            "sis_nome",
            "mod_id",
            "mod_nome",
            "consultar",
            "inserir",
            "alterar",
            "excluir",
        ]
        linhas = [
            (1, "CoreSSO", 3, "Usuários", True, True, False, False),
        ]
        mock_cursor = MagicMock()
        mock_cursor.description = [(c,) for c in colunas]
        mock_cursor.fetchall.return_value = linhas
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        with patch("pyodbc.connect", return_value=mock_conn):
            resultado = buscar_permissoes_usuario_coresso(["g1", "g2"])

        assert resultado == [
            {
                "sis_id": 1,
                "sis_nome": "CoreSSO",
                "mod_id": 3,
                "mod_nome": "Usuários",
                "consultar": True,
                "inserir": True,
                "alterar": False,
                "excluir": False,
            }
        ]
        chamada = mock_cursor.execute.call_args
        assert chamada.args[1] == ("g1", "g2")


class TestIdCoressoResultadoUsuario:
    """Verifica o identificador no resultado da consulta pontual."""

    def test_id_coresso_nulo_retorna_none(self) -> None:
        """Mantém None quando a coluna de origem está nula."""
        rows = [
            (
                "7777777",
                "11122233344",
                "Joao Silva",
                "teste@teste.com",
                1,
                "g1",
                "Admin",
                42,
                "SGP",
                None,
            ),
        ]

        resultado = _montar_resultado_usuario(rows)

        assert resultado["id_coresso"] is None
        assert resultado["login"] == "7777777"
        assert 42 in resultado["sistemas"]


class TestIdCoressoComplementoSe1426:
    """Verifica que o SE1426 não é origem de id_coresso."""

    def test_complemento_nao_substitui_id_do_coresso(
        self,
        settings: Any,
    ) -> None:
        """Completa CPF e e-mail mantendo o ID do CoreSSO.

        Args:
            settings: Configurações Django isoladas pelo pytest.
        """
        settings.CORESSO_DB_SERVIDOR = "srv"

        linhas = [
            (
                "7777777",
                "",
                "Joao Silva",
                "",
                1,
                "g1",
                "Admin",
                42,
                "SGP",
                _ID_CORESSO,
            ),
        ]

        conexao = MagicMock()
        conexao.cursor.return_value.fetchall.return_value = linhas

        complemento = {
            "cpf": "11122233344",
            "email": "teste@teste.com",
        }

        with (
            patch(
                "apps.extracao.services.usuarios."
                "conexoes_db.conectar_coresso",
                return_value=conexao,
            ),
            patch(
                "apps.extracao.services.usuarios."
                "buscar_complemento_se1426",
                return_value=complemento,
            ) as mock_complemento,
        ):
            resultado = buscar_dados_usuario_coresso(
                "7777777"
            )

        assert resultado is not None
        assert resultado["id_coresso"] == _ID_CORESSO
        assert resultado["cpf"] == "11122233344"
        assert resultado["email"] == "teste@teste.com"

        mock_complemento.assert_called_once_with("7777777")
        conexao.close.assert_called_once_with()
