"""
analise.py — ETAPAS 3 e 4: INVESTIGAÇÃO DAS MUDANÇAS E DA ORIGEM DOS VOTOS

Natureza de cada resultado (o painel exibe essa classificação):
  OBSERVADO   — contagens e somas tiradas diretamente da base por seção.
  CONTÁBIL    — identidades aritméticas entre os totais (exatas, sem hipótese).
  ASSOCIAÇÃO  — correlações e regressões entre territórios (não são causais).
  ESTIMATIVA  — inferência ecológica de fluxos (inferencia.py), com incerteza.

Todas as saídas são derivadas da base por seção (data/<modo>/base/secoes.parquet).
"""

from __future__ import annotations

import json
import re
import logging

import duckdb
import numpy as np
import pandas as pd
import statsmodels.api as sm

import config as cfg
import inferencia

log = logging.getLogger(__name__)

NIVEIS = {"brasil": [], "uf": ["SG_UF"], "municipio": ["SG_UF", "CD_MUNICIPIO"],
          "zona": ["SG_UF", "CD_MUNICIPIO", "NR_ZONA"]}



def _col0(df, col):
    """Coluna numérica com ausentes = 0 (0 se a coluna não existir, p.ex. bases antigas)."""
    return df[col].fillna(0) if col in df.columns else 0

def carregar_secoes(c: cfg.Caminhos) -> pd.DataFrame:
    """Lê só as colunas usadas nas análises (sem textos de endereço, rastreio de
    linhas e quantidades brutas do detalhe) para caber na memória em escala nacional."""
    import pyarrow.parquet as pq
    nomes = pq.read_schema(c.secoes).names
    fora = ("DET_", "LINHA_", "MEMBRO_", "NM_LOCAL", "DS_ENDERECO", "DIAGNOSTICO", "TIPO_SECAO",
            "SECAO_PRINCIPAL", "LAT_", "LON_", "TEM_", "N_LINHAS", "MAX_COPIAS", "NR_LOCAL", "ST_VOTO",
            "NM_MUNICIPIO_", "QUALIDADE_COMPARACAO", "TTE_", "N_VOTAVEIS")
    cols = [n for n in nomes if not n.startswith(fora)]
    df = pd.read_parquet(c.secoes, columns=cols)
    # Percentuais e variações em p.p. não precisam de float64: metade da memória.
    # (Contagens continuam inteiras/float64 para somas exatas.)
    pref = ("PA_", "PC_", "PV_", "DPA_", "DPC_", "DPV_", "CRESC_", "PART_")
    for col in df.columns:
        if col.startswith(pref) and df[col].dtype == "float64":
            df[col] = df[col].astype("float32")
    log.info("Seções carregadas para análise: %d (%.0f MB)", len(df), df.memory_usage(deep=False).sum() / 1e6)
    return df


def _wcorr(x, y, w) -> float:
    m = np.isfinite(x) & np.isfinite(y) & np.isfinite(w)
    if m.sum() < 3:
        return np.nan
    x, y, w = x[m], y[m], w[m]
    mx, my = np.average(x, weights=w), np.average(y, weights=w)
    cov = np.average((x - mx) * (y - my), weights=w)
    sx, sy = np.sqrt(np.average((x - mx) ** 2, weights=w)), np.sqrt(np.average((y - my) ** 2, weights=w))
    return float(cov / (sx * sy)) if sx > 0 and sy > 0 else np.nan


# ===========================================================================
# ETAPA 3 — Perguntas 1 a 9 (OBSERVADO), por nível
# ===========================================================================
def indicadores_secao(df: pd.DataFrame) -> pd.DataFrame:
    """Colunas booleanas por seção usadas nas perguntas (só faz sentido em pareadas)."""
    p = df["STATUS_PAREAMENTO"].eq("PAREADA")
    out = pd.DataFrame(index=df.index)
    out["PAREADA"] = p
    out["Q1_LULA_CRESCEU"] = p & (df["D_LULA"] > 0)
    out["Q1_LULA_CAIU"] = p & (df["D_LULA"] < 0)
    out["Q2_FLAVIO_CRESCEU"] = p & (df["D_FLAVIO"] > 0)
    out["Q2_FLAVIO_CAIU"] = p & (df["D_FLAVIO"] < 0)
    out["Q3_LULA_SUPEROU_ABS"] = p & (df["D_LULA"] > df["D_FLAVIO"])
    out["Q3_LULA_SUPEROU_PROP"] = p & (df["CRESC_LULA_PCT"] > df["CRESC_FLAVIO_PCT"])
    out["Q3_LULA_SUPEROU_PP_APTOS"] = p & (df["DPA_LULA"] > df["DPA_FLAVIO"])
    out["Q4_INVERSAO"] = p & df["INVERSAO"].fillna("").str.contains("→")
    out["Q4_INV_PRO_LULA"] = p & df["INVERSAO"].isin(["Flávio → Lula", "Empate → Lula"])
    out["Q4_INV_PRO_FLAVIO"] = p & df["INVERSAO"].isin(["Lula → Flávio", "Empate → Flávio"])
    out["Q5_ABST_SUBIU"] = p & (df["D_ABSTENCOES"] > 0)
    out["Q5_ABST_CAIU"] = p & (df["D_ABSTENCOES"] < 0)
    out["Q6_BRANCOS_SUBIU"] = p & (df["D_BRANCOS"] > 0)
    out["Q6_BRANCOS_CAIU"] = p & (df["D_BRANCOS"] < 0)
    out["Q6_NULOS_SUBIU"] = p & (df["D_NULOS"] > 0)
    out["Q6_NULOS_CAIU"] = p & (df["D_NULOS"] < 0)
    for x, nome in (("LULA", "LULA"), ("FLAVIO", "FLAVIO")):
        for d in ("PA", "PC", "PV"):
            out[f"Q9_{nome}_CRESCEU_E_PERDEU_{d}"] = p & (df[f"D_{x}"] > 0) & (df[f"D{d}_{x}"] < 0)
    return out


def tabela_perguntas(df: pd.DataFrame, ind: pd.DataFrame, chaves: list[str]) -> pd.DataFrame:
    """Contagens e somas das perguntas 1–9 para um nível de agregação (vetorizado)."""
    b = pd.DataFrame({k: df[k] for k in chaves}) if chaves else pd.DataFrame({"_t": np.ones(len(df))})
    b = pd.concat([b, ind.astype("int64")], axis=1)
    so = lambda mask, col: df[col].where(ind[mask], 0).fillna(0)
    b["Q1_SALDO_LULA_ONDE_CRESCEU"] = so("Q1_LULA_CRESCEU", "D_LULA")
    b["Q1_SALDO_LULA_ONDE_CAIU"] = so("Q1_LULA_CAIU", "D_LULA")
    b["Q2_SALDO_FLAVIO_ONDE_CRESCEU"] = so("Q2_FLAVIO_CRESCEU", "D_FLAVIO")
    b["Q2_SALDO_FLAVIO_ONDE_CAIU"] = so("Q2_FLAVIO_CAIU", "D_FLAVIO")
    b["Q4_APTOS_SECOES_INVERTIDAS"] = so("Q4_INVERSAO", "APTOS_2")
    b["Q4_COMPARECIMENTO_SECOES_INVERTIDAS"] = so("Q4_INVERSAO", "COMPARECIMENTO_2")
    b["Q4_CONTRIB_MARGEM_INVERTIDAS"] = so("Q4_INVERSAO", "CONTRIB_MARGEM")
    b["Q5_D_ABST_ONDE_SUBIU"] = so("Q5_ABST_SUBIU", "D_ABSTENCOES")
    b["Q5_D_ABST_ONDE_CAIU"] = so("Q5_ABST_CAIU", "D_ABSTENCOES")
    b["Q6_D_BRANCOS_PAREADAS"] = so("PAREADA", "D_BRANCOS")
    b["Q6_D_NULOS_PAREADAS"] = so("PAREADA", "D_NULOS")
    b["COMPARECIMENTO_2_TOTAL"] = df["COMPARECIMENTO_2"].fillna(0)
    g = b.groupby(chaves or ["_t"], sort=True)
    out = g.sum(numeric_only=True).reset_index().drop(columns=["_t"], errors="ignore")
    out = out.rename(columns={"PAREADA": "N_PAREADAS"})
    out["Q4_PESO_COMPARECIMENTO_PCT"] = (out["Q4_COMPARECIMENTO_SECOES_INVERTIDAS"]
                                         / out["COMPARECIMENTO_2_TOTAL"].replace(0, np.nan) * 100)
    return out


def q5_abstencao(df: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Relação entre variação da abstenção e desempenho (seções estáveis)."""
    e = df[df["ESTAVEL"] & ~df["F_EXTERIOR"]].copy()
    w = e["APTOS_1"].to_numpy(float)
    corr = {f"corr(ΔAbstenção p.p., {nome})": _wcorr(e["DPA_ABST"].to_numpy(float), e[col].to_numpy(float), w)
            for col, nome in (("DPA_LULA", "ΔLula p.p. aptos"), ("DPA_FLAVIO", "ΔFlávio p.p. aptos"),
                              ("DPV_MARGEM", "Δmargem p.p. válidos"))}
    e["FAIXA_D_ABST"] = pd.qcut(e["DPA_ABST"], 10, duplicates="drop")
    faixas = (e.groupby("FAIXA_D_ABST", observed=True)
               .apply(lambda g: pd.Series({
                   "N_SECOES": len(g),
                   "D_ABST_PP_MEDIA": np.average(g["DPA_ABST"], weights=g["APTOS_1"]),
                   "D_LULA_PP_APTOS": np.average(g["DPA_LULA"], weights=g["APTOS_1"]),
                   "D_FLAVIO_PP_APTOS": np.average(g["DPA_FLAVIO"], weights=g["APTOS_1"]),
                   "D_MARGEM_PP_VALIDOS": np.average(g["DPV_MARGEM"].fillna(0), weights=g["APTOS_1"])}),
                      include_groups=False).reset_index())
    faixas["FAIXA_D_ABST"] = faixas["FAIXA_D_ABST"].astype(str)
    return faixas, corr


def q7_eliminados(df: pd.DataFrame, eliminados: list[int], nomes: dict) -> pd.DataFrame:
    """Comportamento no 2T das seções onde os eliminados foram fortes.

    Quintis NACIONAIS da participação do eliminado nos válidos do 1T (mesmos
    cortes para todas as UFs, para que "quintil 5" signifique o mesmo em todo lugar).
    """
    e = df[df["ESTAVEL"] & ~df["F_EXTERIOR"]].copy()
    linhas = []
    for col, rotulo in [("PV_OUTROS_1", "Todos os eliminados")] + [(f"PV_C{nr}_1", nomes.get(nr, f"Nº {nr}"))
                                                                  for nr in eliminados]:
        if col not in e or e[col].nunique() < 5:
            continue
        ev = e[e[col].notna()].copy()
        ev["_Q"] = pd.qcut(ev[col].rank(method="first"), 5, labels=[1, 2, 3, 4, 5]).astype(int)
        for escopo, sub in [("Brasil", ev)] + list(ev.groupby("SG_UF")):
            for k, g in sub.groupby("_Q"):
                o1 = g["OUTROS_1"].sum()
                linhas.append(dict(
                    ESCOPO=escopo, ELIMINADO=rotulo, QUINTIL=int(k), N_SECOES=len(g),
                    PV_ELIMINADO_1T_MEDIO=np.average(g[col], weights=g["APTOS_1"]),
                    VOTOS_ELIMINADOS_1T=o1, D_LULA=g["D_LULA"].sum(), D_FLAVIO=g["D_FLAVIO"].sum(),
                    D_LULA_SOBRE_ELIMINADOS=g["D_LULA"].sum() / o1 if o1 else np.nan,
                    D_FLAVIO_SOBRE_ELIMINADOS=g["D_FLAVIO"].sum() / o1 if o1 else np.nan,
                    D_MARGEM_PP_VALIDOS=np.average(g["DPV_MARGEM"].fillna(0), weights=g["APTOS_1"]),
                    D_ABST_PP=np.average(g["DPA_ABST"], weights=g["APTOS_1"]),
                    D_INVALIDOS_PP=np.average(g["DPC_INVALIDOS"].fillna(0), weights=g["APTOS_1"])))
    return pd.DataFrame(linhas)


def q8_concentracao(c: cfg.Caminhos) -> dict:
    """Quantas unidades respondem pela mudança nacional da margem."""
    out = {}
    for nivel in ("municipio", "zona"):
        a = pd.read_parquet(c.agregado(nivel), columns=["CONTRIB_MARGEM"])
        pos = a.loc[a["CONTRIB_MARGEM"] > 0, "CONTRIB_MARGEM"].sort_values(ascending=False)
        neg = a.loc[a["CONTRIB_MARGEM"] < 0, "CONTRIB_MARGEM"].sort_values()
        out[nivel] = dict(
            total_liquido=float(a["CONTRIB_MARGEM"].sum()), bruto_pro_lula=float(pos.sum()),
            bruto_pro_flavio=float(neg.sum()), n_pro_lula=int(len(pos)), n_pro_flavio=int(len(neg)),
            n_para_50pct_do_bruto_pro_lula=int((pos.cumsum() < .5 * pos.sum()).sum() + 1) if len(pos) else 0,
            n_para_50pct_do_bruto_pro_flavio=int((neg.cumsum() > .5 * neg.sum()).sum() + 1) if len(neg) else 0)
    return out


# ===========================================================================
# Pergunta 10 — mudanças estatisticamente atípicas
# ===========================================================================
def q10_atipicas(df: pd.DataFrame) -> pd.DataFrame:
    """Resíduo do swing da margem após controlar perfil inicial e o padrão local.

    Modelo (seções estáveis): ΔMargem(p.p. válidos) ~ perfil 1T [%Lula, %eliminados,
    %inválidos, %abstenção, log(aptos)] + efeito fixo do município (ou da UF para
    municípios com menos de 5 seções). O resíduo é padronizado por um desvio
    robusto (MAD) DENTRO do quintil de tamanho da seção, para que seções
    pequenas — naturalmente mais voláteis — sejam comparadas entre si.
    """
    e = df[df["ESTAVEL"] & ~df["F_EXTERIOR"] & df["DPV_MARGEM"].notna()].copy()
    n_mun = e.groupby(["SG_UF", "CD_MUNICIPIO"])["NR_SECAO"].transform("size")
    e["GRUPO_FE"] = np.where(n_mun >= 5, e["SG_UF"] + "-" + e["CD_MUNICIPIO"].astype(str), "UF-" + e["SG_UF"])
    xs = ["PV_LULA_1", "PV_OUTROS_1", "PC_INVALIDOS_1", "PA_ABST_1"]
    e["LOG_APTOS"] = np.log(e["APTOS_1"].clip(lower=1))
    xs.append("LOG_APTOS")
    cols = ["DPV_MARGEM"] + xs
    e = e.dropna(subset=cols)
    # Média do grupo SEM a própria seção (leave-one-out): evita que uma seção
    # atípica puxe a própria referência e encolha seu resíduo.
    soma = e.groupby("GRUPO_FE")[cols].transform("sum")
    n = e.groupby("GRUPO_FE")["DPV_MARGEM"].transform("size").to_numpy()[:, None]
    dm = e[cols] - (soma - e[cols]) / np.maximum(n - 1, 1)
    beta, *_ = np.linalg.lstsq(dm[xs].to_numpy(), dm["DPV_MARGEM"].to_numpy(), rcond=None)
    e["ESPERADO_DPV_MARGEM"] = e["DPV_MARGEM"] - (dm["DPV_MARGEM"] - dm[xs].to_numpy() @ beta)
    e["RESIDUO"] = dm["DPV_MARGEM"] - dm[xs].to_numpy() @ beta

    def robusto(r):
        med = r.median()
        mad = 1.4826 * (r - med).abs().median()
        return (r - med) / (mad if mad > 0 else r.std() or 1)
    e["Z_ROBUSTO"] = e.groupby("QUINTIL_APTOS")["RESIDUO"].transform(robusto)
    e["ATIPICA"] = e["Z_ROBUSTO"].abs() > cfg.LIMIAR_Z_ATIPICO

    expl = []
    for r in e.itertuples():
        motivos = []
        if r.VALIDOS_1 < 100:
            motivos.append("seção pequena (<100 votos válidos): maior variação aleatória")
        if r.F_APTOS_MUDOU:
            motivos.append("aptos mudaram entre turnos")
        if r.F_TRANSITO:
            motivos.append("seção de voto em trânsito (eleitorado diferente)")
        if abs(r.DPA_ABST) > 10:
            motivos.append(f"comparecimento mudou {r.DPA_ABST:+.1f} p.p. dos aptos")
        if r.PV_OUTROS_1 > 25:
            motivos.append(f"eliminados tinham {r.PV_OUTROS_1:.0f}% dos válidos no 1º turno")
        if r.GRUPO_FE.startswith("UF-"):
            motivos.append("município com poucas seções (comparada à UF)")
        expl.append("; ".join(motivos) if motivos else "sem fator mecânico evidente — verificar no detalhe")
    e["FATORES_POSSIVEIS"] = expl
    log.info("Q10: %d seções avaliadas, %d atípicas (|z| > %.1f). Coeficientes: %s", len(e), e["ATIPICA"].sum(),
             cfg.LIMIAR_Z_ATIPICO, dict(zip(xs, np.round(beta, 3))))
    return e[["CHAVE_SECAO", "ESPERADO_DPV_MARGEM", "RESIDUO", "Z_ROBUSTO", "ATIPICA", "FATORES_POSSIVEIS"]]


# ===========================================================================
# ETAPA 4A — Contabilidade exata (CONTÁBIL)
# ===========================================================================
def contabilidade(c: cfg.Caminhos, df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """ΔLula + ΔFlávio = Eliminados(1T) − Outros(2T) + ΔComparecimento − ΔBrancos − ΔNulos − ΔAnulados − ΔEspeciais

    ΔComparecimento vem do arquivo de DETALHE (QT_COMPARECIMENTO), enquanto
    os votos vêm do arquivo de VOTAÇÃO — por isso a identidade é uma checagem
    real entre duas fontes, não uma tautologia: o resíduo é exatamente
    ΔVotos totais − ΔComparecimento e deve ser zero.
       ΔComparecimento = ΔAptos − ΔAbstenções   (segunda checagem, só detalhe)

    Calculada sobre TODAS as seções de cada turno (bate com os totais oficiais).
    Também separa a parte pareada da parte vinda de seções presentes em um só turno.
    """
    saida = {}
    for nivel, chaves in NIVEIS.items():
        if nivel == "zona":
            continue
        a = pd.read_parquet(c.agregado(nivel))
        t = pd.DataFrame({k: a[k] for k in chaves})
        t["D_LULA"], t["D_FLAVIO"] = a["D_LULA"], a["D_FLAVIO"]
        t["SOMA_FINALISTAS"] = a["D_LULA"] + a["D_FLAVIO"]
        t["ELIMINADOS_1T"] = a["OUTROS_1"]
        t["OUTROS_2T"] = a["OUTROS_2"].fillna(0)
        t["D_VOTOS_TOTAIS"] = a["D_VOTOS_TOTAL"]
        t["D_BRANCOS"], t["D_NULOS"], t["D_ANULADOS"] = a["D_BRANCOS"], a["D_NULOS"], a["D_ANULADOS"]
        t["D_NULOS_TECNICOS"] = a["NULOS_TEC_2"].fillna(0) - a["NULOS_TEC_1"].fillna(0)
        t["D_ESPECIAIS_OUTROS"] = a["ESP_DESC_2"].fillna(0) - a["ESP_DESC_1"].fillna(0)
        t["D_APTOS"], t["D_ABSTENCOES"] = a["D_APTOS"], a["D_ABSTENCOES"]
        t["D_COMPARECIMENTO"] = a["D_COMPARECIMENTO"]
        t["RESIDUO_IDENTIDADE_VOTOS"] = t["SOMA_FINALISTAS"] - (
            t["ELIMINADOS_1T"] - t["OUTROS_2T"] + t["D_COMPARECIMENTO"] - t["D_BRANCOS"] - t["D_NULOS"]
            - t["D_NULOS_TECNICOS"] - t["D_ANULADOS"] - t["D_ESPECIAIS_OUTROS"])
        t["AJUSTE_VOTOS_X_COMPARECIMENTO"] = t["D_VOTOS_TOTAIS"] - t["D_COMPARECIMENTO"]
        t["RESIDUO_IDENTIDADE_COMPARECIMENTO"] = t["D_COMPARECIMENTO"] - (t["D_APTOS"] - t["D_ABSTENCOES"])
        saida[nivel] = t
        t.to_parquet(c.analise / f"contabil_{nivel}.parquet", index=False)

    # Decomposição pareadas x não pareadas (nacional e por UF)
    for nivel, chaves in (("brasil", []), ("uf", ["SG_UF"])):
        d = df.assign(_g=1)
        g = d.groupby(chaves + ["STATUS_PAREAMENTO"]) if chaves else d.groupby("STATUS_PAREAMENTO")
        dec = g.agg(N_SECOES=("CHAVE_SECAO", "size"),
                    LULA_1=("LULA_1", "sum"), LULA_2=("LULA_2", "sum"),
                    FLAVIO_1=("FLAVIO_1", "sum"), FLAVIO_2=("FLAVIO_2", "sum"),
                    CONTRIB_MARGEM=("CONTRIB_MARGEM", "sum")).reset_index()
        dec["CONTRIB_D_LULA"] = dec["LULA_2"] - dec["LULA_1"]
        dec["CONTRIB_D_FLAVIO"] = dec["FLAVIO_2"] - dec["FLAVIO_1"]
        dec.to_parquet(c.analise / f"contabil_cobertura_{nivel}.parquet", index=False)
        saida[f"cobertura_{nivel}"] = dec
    return saida


# ===========================================================================
# ETAPA 4B — Associações territoriais (ASSOCIAÇÃO)
# ===========================================================================
def associacoes(df: pd.DataFrame, eliminados_ind: list[int], nomes: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Correlações ponderadas e regressões com efeitos fixos (seções estáveis).

    Unidades: pontos percentuais dos aptos. Variáveis do 1T usam aptos do 1T;
    do 2T, aptos do 2T. Erros-padrão agrupados por município.
    """
    e = df[df["ESTAVEL"] & ~df["F_EXTERIOR"]].copy()
    e["PA_INVALIDOS_1"] = (e["BRANCOS_1"] + e["NULOS_1"] + _col0(e, "NULOS_TEC_1") + e["ANULADOS_1"]) / e["APTOS_1"] * 100
    e["DPA_INVALIDOS"] = ((e["BRANCOS_2"] + e["NULOS_2"] + _col0(e, "NULOS_TEC_2") + e["ANULADOS_2"]) / e["APTOS_2"] * 100
                          - e["PA_INVALIDOS_1"])
    demais = [c for c in e.columns if re.fullmatch(r"PA_C\d+_1", c)
              and int(c[4:-2]) not in eliminados_ind]
    e["PA_DEMAIS_ELIM_1"] = e[demais].sum(axis=1) if demais else 0.0
    xs = [f"PA_C{nr}_1" for nr in eliminados_ind] + (["PA_DEMAIS_ELIM_1"] if demais else []) + \
         ["PA_INVALIDOS_1", "PA_ABST_1", "DPA_ABST", "DPA_INVALIDOS"]
    rot = {f"PA_C{nr}_1": f"% aptos em {nomes.get(nr, nr)} (1T)" for nr in eliminados_ind}
    rot.update({"PA_DEMAIS_ELIM_1": "% aptos nos demais eliminados (1T)",
                "PA_INVALIDOS_1": "% aptos brancos+nulos (1T)", "PA_ABST_1": "% abstenção (1T)",
                "DPA_ABST": "Δ abstenção (p.p.)", "DPA_INVALIDOS": "Δ brancos+nulos (p.p. aptos)"})
    ys = {"DPA_LULA": "Δ Lula (p.p. aptos)", "DPA_FLAVIO": "Δ Flávio (p.p. aptos)",
          "DPA_MARGEM": "Δ margem Lula−Flávio (p.p. aptos)"}
    e = e.dropna(subset=list(ys) + xs)
    w = e["APTOS_1"].to_numpy(float)

    # Correlações ponderadas: Brasil e por UF
    corr = []
    for escopo, g in [("Brasil", e)] + list(e.groupby("SG_UF")):
        wg = g["APTOS_1"].to_numpy(float)
        for x in xs:
            for y in ys:
                corr.append(dict(ESCOPO=escopo, X=rot[x], Y=ys[y], CORR=_wcorr(g[x].to_numpy(float),
                                                                               g[y].to_numpy(float), wg),
                                 N=len(g)))
    corr = pd.DataFrame(corr)

    # Regressões: efeito fixo de UF e efeito fixo de município (within), WLS, cluster por município
    coefs = []
    cluster = pd.factorize(e["SG_UF"] + "-" + e["CD_MUNICIPIO"].astype(str))[0]
    for fe_nome, fe in (("Efeito fixo de UF", e["SG_UF"]),
                        ("Efeito fixo de município", e["SG_UF"] + "-" + e["CD_MUNICIPIO"].astype(str))):
        cols = list(ys) + xs
        mw = e[cols].mul(w, axis=0).groupby(fe.values).transform("sum").div(
            pd.Series(w, index=e.index).groupby(fe.values).transform("sum"), axis=0)
        dm = e[cols] - mw
        for y in ys:
            try:
                mod = sm.WLS(dm[y], dm[xs], weights=w).fit(cov_type="cluster", cov_kwds={"groups": cluster})
            except Exception as exc:  # noqa: BLE001
                log.warning("Regressão %s/%s falhou: %s", fe_nome, y, exc)
                continue
            ci = mod.conf_int()
            for x in xs:
                coefs.append(dict(MODELO=fe_nome, Y=ys[y], X=rot[x], COEF=mod.params[x], EP=mod.bse[x],
                                  IC_INF=ci.loc[x, 0], IC_SUP=ci.loc[x, 1], P_VALOR=mod.pvalues[x],
                                  R2_WITHIN=mod.rsquared, N=int(mod.nobs)))
    return corr, pd.DataFrame(coefs)


# ===========================================================================
# Orquestração
# ===========================================================================
def executar(c: cfg.Caminhos, eliminados: list[int]) -> dict:
    df = carregar_secoes(c)
    cand = pd.read_parquet(c.candidatos)
    nomes = dict(zip(cand["NR_VOTAVEL"].astype(int), cand["NM_VOTAVEL"]))
    ordem = (cand.query("NR_TURNO == 1 and CATEGORIA == 'CANDIDATO'")
                 .sort_values("VOTOS", ascending=False)["NR_VOTAVEL"].astype(int).tolist())
    resumo: dict = {"modo": c.modo, "natureza": "OBSERVADO salvo indicação"}

    # --- Perguntas 1–9 por nível
    ind = indicadores_secao(df)
    for nivel, chaves in NIVEIS.items():
        tabela_perguntas(df, ind, chaves).to_parquet(c.analise / f"perguntas_{nivel}.parquet", index=False)
    br = pd.read_parquet(c.analise / "perguntas_brasil.parquet").iloc[0].to_dict()
    resumo["perguntas_brasil"] = {k: (float(v) if isinstance(v, (int, float, np.number)) else v) for k, v in br.items()}

    faixas, corr5 = q5_abstencao(df)
    faixas.to_parquet(c.analise / "q5_abstencao_faixas.parquet", index=False)
    resumo["q5_correlacoes"] = corr5
    q7 = q7_eliminados(df, ordem, nomes)
    q7.to_parquet(c.analise / "q7_eliminados.parquet", index=False)
    resumo["q8_concentracao"] = q8_concentracao(c)

    # --- Pergunta 10
    at = q10_atipicas(df)
    at.to_parquet(c.analise / "q10_atipicas.parquet", index=False)
    resumo["q10"] = dict(n_avaliadas=int(len(at)), n_atipicas=int(at["ATIPICA"].sum()),
                         limiar_z=cfg.LIMIAR_Z_ATIPICO)

    # --- Indicadores por seção (para filtros do painel)
    ind_sec = pd.concat([df[["CHAVE_SECAO"]], ind.drop(columns="PAREADA")], axis=1)
    ind_sec.to_parquet(c.analise / "indicadores_secao.parquet", index=False)

    # --- Origem A: contabilidade
    cont = contabilidade(c, df)
    resumo["contabil_brasil"] = cont["brasil"].iloc[0].to_dict()

    # --- Origem B: associações
    ind_k = ordem[:cfg.N_ELIMINADOS_INDIVIDUAIS]
    corr, coefs = associacoes(df, ind_k, nomes)
    corr.to_parquet(c.analise / "origem_correlacoes.parquet", index=False)
    coefs.to_parquet(c.analise / "origem_regressoes.parquet", index=False)

    # --- Origem C: inferência ecológica (ESTIMATIVA)
    est = df[df["ESTAVEL"] & ~df["F_EXTERIOR"]].copy()
    atip = est["CHAVE_SECAO"].map(at.set_index("CHAVE_SECAO")["ATIPICA"]).fillna(False).astype(bool)
    atip.index = est.index
    mat, uf_tab, diag = inferencia.cenarios(est, ordem, ordem, atipicas=atip)
    rotulos = {f"C{nr}": nomes.get(nr, f"Nº {nr}") for nr in ordem}
    for t in (mat, uf_tab):
        if len(t):
            t["ORIGEM_ROTULO"] = t["ORIGEM_1T"].map(lambda x: rotulos.get(x, x))
    mat.to_parquet(c.analise / "inferencia_matriz.parquet", index=False)
    uf_tab.to_parquet(c.analise / "inferencia_por_uf.parquet", index=False)
    resumo["inferencia"] = {"natureza": "ESTIMATIVA", "diagnosticos": diag,
                            "hipotese": "matriz de transição homogênea entre seções do recorte"}
    resumo["eliminados"] = {str(nr): nomes.get(nr) for nr in ordem}

    (c.analise / "resumo.json").write_text(json.dumps(resumo, ensure_ascii=False, indent=2, default=float),
                                           encoding="utf-8")
    log.info("Análises gravadas em %s", c.analise)
    return resumo
