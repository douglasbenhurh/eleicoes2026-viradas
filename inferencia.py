"""
inferencia.py — ETAPA 4C: ESTIMATIVAS DE MIGRAÇÃO (inferência ecológica)

>>> TUDO NESTE MÓDULO É ESTIMATIVA ESTATÍSTICA, NÃO FATO OBSERVADO. <<<
Os arquivos do TSE não dizem como cada eleitor votou nos dois turnos (o voto é
secreto). O que se estima aqui é uma matriz de transição MÉDIA entre
categorias, compatível com a variação conjunta observada entre seções.

Método — regressão ecológica de Goodman com restrições:
  Para cada seção i (somente seções pareadas com eleitorado estável):
      x_i = proporções do 1º turno sobre os aptos do 1T
            [Lula, Flávio, eliminados..., brancos/nulos, abstenção]   (soma 1)
      y_i = proporções do 2º turno sobre os aptos do 2T
            [Lula, Flávio, brancos/nulos, abstenção]                   (soma 1)
  Estima-se P (linhas = categoria do 1T, colunas = do 2T) minimizando
      Σ_i w_i ‖y_i − x_i P‖²   sujeito a  P ≥ 0  e  cada linha somando 1.

Hipótese central (forte): a matriz de transição é a mesma em todas as seções
do recorte (ou varia sem correlação com a composição do 1T). Se a propensão a
migrar depende do perfil do local, a estimativa é viesada — o "viés
ecológico". Por isso o módulo também calcula:
  * intervalos por bootstrap reamostrando MUNICÍPIOS (preserva correlação local);
  * limites determinísticos de Duncan–Davis (sem hipótese de modelo);
  * cenários de sensibilidade (pesos, agrupamento, exclusões, estimação por UF).
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd
from scipy.optimize import minimize

import config as cfg

log = logging.getLogger(__name__)

COLUNAS_2T = ["LULA", "FLAVIO", "BRANCO_NULO", "ABSTENCAO"]



def _col0(df, col):
    """Coluna numérica com ausentes = 0 (0 se a coluna não existir, p.ex. bases antigas)."""
    return df[col].fillna(0) if col in df.columns else 0

def montar_xy(df: pd.DataFrame, eliminados_ind: list[int], eliminados_todos: list[int]):
    """Matriz X (proporções 1T), Y (proporções 2T) e nomes das linhas."""
    a1 = df["APTOS_1"].to_numpy(float)
    a2 = df["APTOS_2"].to_numpy(float)
    linhas, cols = ["LULA", "FLAVIO"], [df["LULA_1"], df["FLAVIO_1"]]
    resto = [n for n in eliminados_todos if n not in eliminados_ind]
    for nr in eliminados_ind:
        linhas.append(f"C{nr}")
        cols.append(df[f"C{nr}_1"].fillna(0))
    if resto:
        linhas.append("DEMAIS_ELIMINADOS")
        cols.append(sum(df[f"C{nr}_1"].fillna(0) for nr in resto))
    linhas += ["BRANCO_NULO", "ABSTENCAO"]
    cols += [df["BRANCOS_1"] + df["NULOS_1"] + _col0(df, "NULOS_TEC_1") + df["ANULADOS_1"], df["ABSTENCOES_1"]]
    X = np.column_stack([np.asarray(c, float) for c in cols]) / a1[:, None]
    Y = np.column_stack([df["LULA_2"], df["FLAVIO_2"],
                         df["BRANCOS_2"] + df["NULOS_2"] + _col0(df, "NULOS_TEC_2") + df["ANULADOS_2"],
                         df["ABSTENCOES_2"]]).astype(float) / a2[:, None]
    return X, Y, linhas


def _resolver(A: np.ndarray, B: np.ndarray, P0: np.ndarray | None = None) -> np.ndarray:
    """min tr(PᵀAP) − 2 tr(PᵀB)  s.a.  P ≥ 0, P·1 = 1   (QP convexo, SLSQP)."""
    R, C = B.shape
    escala = max(np.abs(A).max(), 1e-12)
    A_, B_ = A / escala, B / escala

    def f(p):
        P = p.reshape(R, C)
        return float(np.sum(P * (A_ @ P)) - 2 * np.sum(P * B_))

    def g(p):
        P = p.reshape(R, C)
        return (2 * (A_ @ P) - 2 * B_).ravel()

    cons = [{"type": "eq", "fun": (lambda p, r=r: p.reshape(R, C)[r].sum() - 1.0),
             "jac": (lambda p, r=r: np.eye(R)[r].repeat(C) * 1.0)} for r in range(R)]
    x0 = (P0 if P0 is not None else np.full((R, C), 1.0 / C)).ravel()
    res = minimize(f, x0, jac=g, method="SLSQP", bounds=[(0, 1)] * (R * C), constraints=cons,
                   options={"maxiter": 500, "ftol": 1e-12})
    P = np.clip(res.x.reshape(R, C), 0, 1)
    P = P / P.sum(axis=1, keepdims=True)
    # Convergência verificada (não só "terminou"): sucesso do otimizador e
    # restrições satisfeitas antes do recorte/normalização.
    ok = bool(res.success) and np.allclose(res.x.reshape(R, C).sum(axis=1), 1, atol=1e-6) \
        and res.x.min() > -1e-6
    return P, ok


def limites_duncan_davis(X: np.ndarray, Y: np.ndarray, peso: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Limites determinísticos da fração da linha r que foi para a coluna c,
    agregados (média ponderada pelo nº de eleitores da linha r)."""
    R, C = X.shape[1], Y.shape[1]
    lo, hi = np.zeros((R, C)), np.zeros((R, C))
    for r in range(R):
        x = X[:, r]
        n_r = peso * x
        ok = x > 0
        for c in range(C):
            y = Y[:, c]
            b_lo = np.where(ok, np.maximum(0, (y - (1 - x)) / np.where(ok, x, 1)), 0)
            b_hi = np.where(ok, np.minimum(1, y / np.where(ok, x, 1)), 0)
            den = n_r[ok].sum()
            lo[r, c] = (n_r[ok] * b_lo[ok]).sum() / den if den else np.nan
            hi[r, c] = (n_r[ok] * b_hi[ok]).sum() / den if den else np.nan
    return lo, hi


def estimar(df: pd.DataFrame, eliminados_ind: list[int], eliminados_todos: list[int],
            ponderar: bool = True, n_boot: int = cfg.N_BOOTSTRAP, semente: int = cfg.SEMENTE) -> dict:
    """Estimativa pontual, bootstrap por município, limites e diagnósticos."""
    X, Y, linhas = montar_xy(df, eliminados_ind, eliminados_todos)
    w = df["APTOS_1"].to_numpy(float) if ponderar else np.ones(len(df))
    mun = pd.factorize(df["SG_UF"].astype(str) + "-" + df["CD_MUNICIPIO"].astype(str))[0]
    M = mun.max() + 1
    R, C = X.shape[1], Y.shape[1]

    # Estatísticas suficientes por município -> bootstrap barato
    Xw = X * w[:, None]
    A_m = np.zeros((M, R, R))
    B_m = np.zeros((M, R, C))
    np.add.at(A_m, mun, np.einsum("ir,is->irs", Xw, X))
    np.add.at(B_m, mun, np.einsum("ir,ic->irc", Xw, Y))
    P, convergiu = _resolver(A_m.sum(0), B_m.sum(0))
    if not convergiu:
        log.warning("Otimizador NÃO convergiu na estimativa principal (%d seções).", len(df))

    rng = np.random.default_rng(semente)
    boots, falhas_boot = [], 0
    for _ in range(n_boot):
        cont = rng.multinomial(M, np.full(M, 1.0 / M))
        Pb, okb = _resolver(np.tensordot(cont, A_m, 1), np.tensordot(cont, B_m, 1), P)
        if okb:
            boots.append(Pb)
        else:
            falhas_boot += 1   # réplica descartada (e contada), não "consertada"
    boots = np.array(boots) if boots else np.empty((0, R, C))

    # Ajuste: R² ponderado de cada coluna do 2T
    Yhat = X @ P
    r2 = []
    for c in range(C):
        ss_res = np.sum(w * (Y[:, c] - Yhat[:, c]) ** 2)
        ss_tot = np.sum(w * (Y[:, c] - np.average(Y[:, c], weights=w)) ** 2)
        r2.append(1 - ss_res / ss_tot if ss_tot > 0 else np.nan)

    eleitores_linha = (X * df["APTOS_1"].to_numpy(float)[:, None]).sum(0)
    lo, hi = limites_duncan_davis(X, Y, df["APTOS_1"].to_numpy(float))
    reg = []
    for r, ln in enumerate(linhas):
        for c, cl in enumerate(COLUNAS_2T):
            if len(boots):
                ic_inf, ic_sup = np.percentile(boots[:, r, c], [2.5, 97.5])
            else:
                ic_inf = ic_sup = np.nan
            reg.append(dict(
                ORIGEM_1T=ln, DESTINO_2T=cl, FRACAO=P[r, c],
                FRACAO_IC_INF=ic_inf, FRACAO_IC_SUP=ic_sup,
                ELEITORES_ORIGEM=eleitores_linha[r], ELEITORES_ESTIMADOS=P[r, c] * eleitores_linha[r],
                ELEITORES_IC_INF=ic_inf * eleitores_linha[r],
                ELEITORES_IC_SUP=ic_sup * eleitores_linha[r],
                LIMITE_DD_INF=lo[r, c], LIMITE_DD_SUP=hi[r, c],
                NO_LIMITE=bool(P[r, c] < 1e-4 or P[r, c] > 1 - 1e-4)))
    return {"matriz": pd.DataFrame(reg), "r2": dict(zip(COLUNAS_2T, r2)), "n_secoes": int(len(df)),
            "n_municipios": int(M), "linhas": linhas,
            "n_no_limite": int(sum(x["NO_LIMITE"] for x in reg)),
            "convergiu": convergiu, "bootstrap_validas": int(len(boots)), "bootstrap_falhas": int(falhas_boot)}


def cenarios(df: pd.DataFrame, eliminados: list[int], ordem_eliminados: list[int],
             atipicas: pd.Series | None = None, n_boot: int = cfg.N_BOOTSTRAP) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """Executa a estimativa principal e os testes de sensibilidade."""
    k = cfg.N_ELIMINADOS_INDIVIDUAIS
    ind = ordem_eliminados[:k]
    tabelas, diag = [], {}

    def rodar(nome, dados, ind_, ponderar=True, nb=n_boot):
        if len(dados) < 50:
            log.warning("Cenário %s com poucas seções (%d) — ignorado.", nome, len(dados))
            return
        r = estimar(dados, ind_, eliminados, ponderar=ponderar, n_boot=nb)
        tabelas.append(r["matriz"].assign(CENARIO=nome))
        diag[nome] = {k_: r[k_] for k_ in ("r2", "n_secoes", "n_municipios", "n_no_limite", "convergiu",
                                           "bootstrap_validas", "bootstrap_falhas")}
        log.info("Inferência [%s]: %d seções, R² %s", nome, r["n_secoes"],
                 {k_: round(v, 3) for k_, v in r["r2"].items()})

    rodar("Principal", df, ind)
    rodar("Sem ponderação", df, ind, ponderar=False, nb=min(n_boot, 100))
    rodar("Eliminados agrupados", df, [], nb=min(n_boot, 100))
    if atipicas is not None:
        rodar("Sem seções atípicas", df[~atipicas.reindex(df.index).fillna(False)], ind, nb=min(n_boot, 100))
    rodar("Aptos idênticos nos dois turnos", df[df["APTOS_1"] == df["APTOS_2"]], ind, nb=min(n_boot, 100))

    # Heterogeneidade: estimativa separada por UF (sem bootstrap, só pontual)
    # UFs pequenas (ou com 1 município, como o DF) são estimadas JUNTAS num grupo
    # "Demais UFs", para que a soma por UF cubra 100% do recorte.
    por_uf, pequenas = [], []
    for uf, g in df.groupby("SG_UF"):
        if len(g) < 200 or g["CD_MUNICIPIO"].nunique() < 5:
            pequenas.append(uf)
            continue
        r = estimar(g, ind, eliminados, n_boot=0)
        por_uf.append(r["matriz"].assign(SG_UF=uf, N_SECOES=len(g), R2_LULA=r["r2"]["LULA"],
                                         CONVERGIU=r["convergiu"]))
    if pequenas:
        g = df[df["SG_UF"].isin(pequenas)]
        if len(g) >= 50:
            r = estimar(g, ind, eliminados, n_boot=0)
            por_uf.append(r["matriz"].assign(SG_UF="Demais UFs (" + ", ".join(pequenas) + ")", N_SECOES=len(g),
                                             R2_LULA=r["r2"]["LULA"], CONVERGIU=r["convergiu"]))
    uf_tab = pd.concat(por_uf, ignore_index=True) if por_uf else pd.DataFrame()
    if len(uf_tab):
        cobertura = uf_tab.drop_duplicates("SG_UF")["N_SECOES"].sum() / len(df)
        diag["Soma das estimativas por UF"] = {"cobertura_secoes": float(cobertura),
                                               "ufs_agrupadas": pequenas}
        # Estimador alternativo: soma dos fluxos estimados por UF
        soma = (uf_tab.groupby(["ORIGEM_1T", "DESTINO_2T"], as_index=False)
                .agg(ELEITORES_ESTIMADOS=("ELEITORES_ESTIMADOS", "sum")))
        orig = uf_tab.groupby(["ORIGEM_1T", "DESTINO_2T"])["ELEITORES_ORIGEM"].sum().values
        soma["ELEITORES_ORIGEM"] = orig
        soma["FRACAO"] = soma["ELEITORES_ESTIMADOS"] / soma["ELEITORES_ORIGEM"]
        tabelas.append(soma.assign(CENARIO="Soma das estimativas por UF"))
    return pd.concat(tabelas, ignore_index=True), uf_tab, diag
