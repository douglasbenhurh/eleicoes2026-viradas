"""Análises de ponta a ponta sobre um conjunto sintético pequeno (sem rede)."""

import json

import numpy as np
import pandas as pd

import analise
import config as cfg
import extract
import gerar_dados_demo
import transform


def test_analises_rodam_e_contabilidade_fecha(dados_tmp):
    c = cfg.caminhos("demo").criar()
    zips = gerar_dados_demo.gravar_zips(gerar_dados_demo.gerar_tabelas(escala=.3, n_municipios=40, seed=5), c.raw)
    for f, z in zips.items():
        extract.preparar_staging(f, z, c.staging / f"{f}.parquet")
    con = transform.conectar(c)
    info = transform.construir_base(con, c)
    transform.agregar(con, c, info["eliminados"])
    resumo = analise.executar(c, info["eliminados"])

    # Identidades contábeis exatas em todos os níveis
    for nivel in ("brasil", "uf", "municipio"):
        t = pd.read_parquet(c.analise / f"contabil_{nivel}.parquet")
        assert (t["RESIDUO_IDENTIDADE_VOTOS"] == 0).all()
        assert (t["RESIDUO_IDENTIDADE_COMPARECIMENTO"] == 0).all()

    # Perguntas: contagens nacionais = soma das UFs
    br = pd.read_parquet(c.analise / "perguntas_brasil.parquet").iloc[0]
    uf = pd.read_parquet(c.analise / "perguntas_uf.parquet")
    for col in ("Q1_LULA_CRESCEU", "Q4_INVERSAO", "Q1_SALDO_LULA_ONDE_CRESCEU"):
        assert br[col] == uf[col].sum()

    # Contribuições por seção somam a mudança nacional da margem
    s = pd.read_parquet(c.secoes, columns=["CONTRIB_MARGEM"])
    assert s["CONTRIB_MARGEM"].sum() == pd.read_parquet(c.agregado("brasil"))["D_MARGEM_VOTOS"].iloc[0]

    # Inferência: linhas somam 1 e ficam dentro de [0, 1]
    m = pd.read_parquet(c.analise / "inferencia_matriz.parquet")
    p = m[m.CENARIO == "Principal"].groupby("ORIGEM_1T")["FRACAO"].sum()
    assert np.allclose(p, 1, atol=1e-6)
    assert m["FRACAO"].between(0, 1).all()

    # Atípicas: z calculado para as seções estáveis
    at = pd.read_parquet(c.analise / "q10_atipicas.parquet")
    assert at["Z_ROBUSTO"].notna().all() and len(at) > 100
    assert json.loads((c.analise / "resumo.json").read_text())["modo"] == "demo"
