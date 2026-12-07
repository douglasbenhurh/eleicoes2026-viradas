"""Painel: navegação entre níveis e consultas concorrentes (sem rede, em diretório temporário)."""

import threading

import numpy as np
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

import config as cfg
import painel


@pytest.fixture()
def base_painel(dados_tmp):
    """Base mínima em data/demo: duas UFs, dois municípios em SP, duas zonas no primeiro."""
    c = cfg.caminhos("demo").criar()
    rng = np.random.default_rng(1)
    n = 50_000
    pd.DataFrame({"SG_UF": rng.choice(["SP", "RJ"], n), "CD_MUNICIPIO": rng.choice([71072, 60011], n),
                  "NR_ZONA": rng.integers(1, 3, n), "NR_SECAO": np.arange(n),
                  "LULA_2": rng.integers(0, 300, n), "FLAVIO_2": rng.integers(0, 300, n)}
                 ).to_parquet(c.secoes, index=False)
    pd.DataFrame({"SG_UF": ["RJ", "SP"]}).to_parquet(c.agregado("uf"), index=False)
    pd.DataFrame({"SG_UF": ["SP", "SP", "RJ"], "CD_MUNICIPIO": [71072, 70998, 60011],
                  "NM_MUNICIPIO": ["SÃO PAULO", "SANTOS", "RIO DE JANEIRO"]}
                 ).to_parquet(c.agregado("municipio"), index=False)
    pd.DataFrame({"SG_UF": ["SP", "SP", "SP", "RJ"], "CD_MUNICIPIO": [71072, 71072, 70998, 60011],
                  "NR_ZONA": [1, 2, 118, 4]}).to_parquet(c.agregado("zona"), index=False)
    return c


ROTEIRO = """
import streamlit as st
import painel as P
P.seletor_escopo("t")
if st.button("ir", key="ir"):
    P.ir_para("SP", 71072, 2, "SP-71072-0002-0007")
e = P.escopo()
st.text(f"{e['uf']}|{e['mun']}|{e['zona']}|{e['secao']}")
"""


def _escopo_exibido(at):
    return at.text[0].value


def test_navegacao_programatica_nao_e_revertida_pelo_seletor(base_painel):
    """Com `key`, o selectbox guarda o valor antigo entre reruns (Streamlit >= 1.5x). O seletor
    não pode desfazer um `ir_para` (clique em tabela/mapa, página da seção): antes, desfazia, e
    a página da seção entrava em rerun sem fim."""
    at = AppTest.from_string(ROTEIRO, default_timeout=30).run()
    assert not at.exception
    assert _escopo_exibido(at) == "None|None|None|None"

    at.button(key="ir").click().run()
    assert not at.exception
    assert _escopo_exibido(at) == "SP|71072|2|SP-71072-0002-0007"
    assert (at.selectbox(key="t_uf").value, at.selectbox(key="t_mun").value,
            at.selectbox(key="t_zona").value) == ("SP", 71072, 2)

    at.run()  # um rerun qualquer não muda o escopo
    assert _escopo_exibido(at) == "SP|71072|2|SP-71072-0002-0007"


def test_mudanca_no_seletor_atualiza_o_escopo(base_painel):
    at = AppTest.from_string(ROTEIRO, default_timeout=30).run()
    at.selectbox(key="t_uf").select("SP").run()
    assert _escopo_exibido(at) == "SP|None|None|None"
    at.selectbox(key="t_mun").select(71072).run()
    at.selectbox(key="t_zona").select(1).run()
    assert _escopo_exibido(at) == "SP|71072|1|None"

    # Trocar a UF limpa município e zona
    at.selectbox(key="t_uf").select("RJ").run()
    assert not at.exception
    assert _escopo_exibido(at) == "RJ|None|None|None"
    assert at.selectbox(key="t_mun").value is None

    # Depois de um ir_para, o usuário continua podendo mudar o seletor
    at.button(key="ir").click().run()
    at.selectbox(key="t_zona").select(1).run()
    assert _escopo_exibido(at) == "SP|71072|1|None"


def test_consultas_concorrentes_nao_disputam_a_conexao(base_painel, monkeypatch):
    """DuckDB 2.x recusa duas chamadas simultâneas na mesma conexão (ResourceInUseException).
    A conexão do painel é compartilhada por todas as sessões (st.cache_resource), então cada
    consulta precisa de um cursor próprio."""
    conexao = painel._conexao.__wrapped__("demo", ())
    monkeypatch.setattr(painel, "con", lambda: conexao)
    erros = []

    def consultar():
        try:
            for _ in range(15):
                painel.q("SELECT SG_UF, CD_MUNICIPIO, NR_ZONA, sum(LULA_2) - sum(FLAVIO_2) AS m "
                         "FROM secoes GROUP BY ALL ORDER BY m")
        except Exception as exc:  # noqa: BLE001
            erros.append(f"{type(exc).__name__}: {exc}")

    threads = [threading.Thread(target=consultar) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert erros == []
    assert painel.q("SELECT count(*) AS n FROM secoes WHERE SG_UF = ?", ["SP"])["n"].iloc[0] > 0
