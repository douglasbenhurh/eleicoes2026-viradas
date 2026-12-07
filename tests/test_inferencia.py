"""Inferência ecológica: recupera uma matriz conhecida quando a hipótese do modelo vale."""

import numpy as np
import pandas as pd
import pytest

import inferencia


def _simular(P, n_secoes=3000, n_mun=200, seed=1, vies=0.0, fluxo=None):
    rng = np.random.default_rng(seed)
    linhas = []
    fluxo = fluxo if fluxo is not None else {}
    for i in range(n_secoes):
        aptos = int(rng.integers(200, 450))
        # Composição do 1T: Lula, Flávio, C15, Branco/nulo, Abstenção
        x = rng.dirichlet([8, 8, 2, 1, 4])
        n1 = rng.multinomial(aptos, x)
        Pi = P.copy()
        if vies:  # viola a hipótese: propensão C15 -> Lula depende da força local de C15
            d = np.clip(vies * (x[2] - .087), -.25, .25)
            Pi[2] = P[2] + d * np.array([1, -1, 0, 0])
        mov = [rng.multinomial(n1[r], Pi[r]) for r in range(5)]
        fluxo["c15"] = fluxo.get("c15", 0) + n1[2]
        fluxo["c15_lula"] = fluxo.get("c15_lula", 0) + mov[2][0]
        n2 = sum(mov)
        linhas.append(dict(SG_UF="SP", CD_MUNICIPIO=i % n_mun, APTOS_1=aptos, APTOS_2=aptos,
                           LULA_1=n1[0], FLAVIO_1=n1[1], C15_1=n1[2], BRANCOS_1=n1[3], NULOS_1=0, ANULADOS_1=0,
                           ABSTENCOES_1=n1[4], LULA_2=n2[0], FLAVIO_2=n2[1], BRANCOS_2=n2[2], NULOS_2=0,
                           ANULADOS_2=0, ABSTENCOES_2=n2[3]))
    return pd.DataFrame(linhas)


P_VERDADE = np.array([[.92, .02, .03, .03],    # Lula
                      [.02, .93, .02, .03],    # Flávio
                      [.55, .30, .10, .05],    # C15
                      [.30, .20, .40, .10],    # Branco/nulo
                      [.06, .05, .01, .88]])   # Abstenção


def test_recupera_matriz_conhecida():
    df = _simular(P_VERDADE)
    r = inferencia.estimar(df, [15], [15], n_boot=60)
    m = r["matriz"]
    est = m.pivot(index="ORIGEM_1T", columns="DESTINO_2T", values="FRACAO").loc[
        ["LULA", "FLAVIO", "C15", "BRANCO_NULO", "ABSTENCAO"], inferencia.COLUNAS_2T].to_numpy()
    assert np.allclose(est.sum(axis=1), 1, atol=1e-6)
    assert np.abs(est - P_VERDADE).max() < 0.06
    # A verdade fica dentro do intervalo de bootstrap na maioria das células
    m["VERDADE"] = [P_VERDADE[["LULA", "FLAVIO", "C15", "BRANCO_NULO", "ABSTENCAO"].index(o),
                              inferencia.COLUNAS_2T.index(d)] for o, d in zip(m.ORIGEM_1T, m.DESTINO_2T)]
    dentro = ((m.VERDADE >= m.FRACAO_IC_INF - .01) & (m.VERDADE <= m.FRACAO_IC_SUP + .01)).mean()
    assert dentro > .8


def test_limites_duncan_davis_contem_a_verdade():
    df = _simular(P_VERDADE, n_secoes=800)
    m = inferencia.estimar(df, [15], [15], n_boot=0)["matriz"]
    for r in m.itertuples():
        o = ["LULA", "FLAVIO", "C15", "BRANCO_NULO", "ABSTENCAO"].index(r.ORIGEM_1T)
        d = inferencia.COLUNAS_2T.index(r.DESTINO_2T)
        assert r.LIMITE_DD_INF - 1e-9 <= P_VERDADE[o, d] <= r.LIMITE_DD_SUP + 1e-9


def test_vies_ecologico_desloca_a_estimativa():
    """Documenta a limitação: com heterogeneidade correlacionada, o estimador erra."""
    fluxo = {}
    df = _simular(P_VERDADE, vies=4.0, seed=7, fluxo=fluxo)
    verdade = fluxo["c15_lula"] / fluxo["c15"]          # fração realmente ocorrida na simulação
    m = inferencia.estimar(df, [15], [15], n_boot=0)["matriz"]
    est = m.query("ORIGEM_1T == 'C15' and DESTINO_2T == 'LULA'")["FRACAO"].iloc[0]
    assert abs(est - verdade) > 0.05, (est, verdade)
