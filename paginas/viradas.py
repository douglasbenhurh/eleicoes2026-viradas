"""Investigação de viradas: rankings de mudança de liderança e de margem."""

import numpy as np
import pandas as pd
import plotly.express as px
import streamlit as st

import painel as P

P.cabecalho("Viradas e mudança de margem",
            "Onde a margem Lula − Flávio mais mudou — em votos e em proporção — e onde a liderança inverteu.")
P.faixa_modo_e_gate()
P.seletor_escopo("vir")
P.selo("OBSERVADO")

c1, c2, c3, c4 = st.columns(4)
nivel = c1.selectbox("Unidade", ["Seção", "Local de votação", "Zona", "Município", "Estado"])
medida = c2.selectbox("Medida", ["Δ margem em votos (impacto absoluto)",
                                 "Δ margem em p.p. dos válidos (mudança proporcional)",
                                 "Δ margem em p.p. — padronizada no porte (z)"])
min_apt = c3.number_input("Eleitorado mínimo (aptos 2º turno)", 0, 10_000_000,
                          100 if nivel == "Seção" else 0, step=50)
n = c4.slider("Itens por ranking", 5, 100, 20)
st.caption("Rankings absolutos favorecem unidades grandes; os proporcionais, unidades pequenas. "
           "A versão padronizada compara cada unidade só com as de porte semelhante (quintis de aptos).")

filt, par = P.filtro_sql()
if nivel == "Seção":
    d = P.q(f"""SELECT CHAVE_SECAO AS UNIDADE, NM_MUNICIPIO, SG_UF, CD_MUNICIPIO, NR_ZONA, APTOS_2,
                       D_MARGEM_VOTOS, DPV_MARGEM, INVERSAO, LIDER_1, LIDER_2, QUINTIL_APTOS
                FROM secoes WHERE {filt} AND STATUS_PAREAMENTO = 'PAREADA' AND COMPARAVEL""", par)
    d["PORTE_GRUPO"] = d["QUINTIL_APTOS"]
else:
    tab = {"Local de votação": "local", "Zona": "zona", "Município": "municipio", "Estado": "uf"}[nivel]
    d = P.agregado(tab).copy()
    _, cols, vals = P.nivel_atual()
    for c_, v_ in zip(cols, vals):
        if c_ in d:
            d = d[d[c_] == v_]
    nome = {"local": d.get("NM_LOCAL_VOTACAO"), "zona": "Zona " + d.get("NR_ZONA", pd.Series(dtype=str)).astype(str),
            "municipio": d.get("NM_MUNICIPIO"), "uf": d.get("SG_UF")}[tab]
    d["UNIDADE"] = nome.astype(str)
    if tab in ("local", "zona"):
        d["UNIDADE"] = d["UNIDADE"] + " · " + d["NM_MUNICIPIO"].astype(str).str.title() + "/" + d["SG_UF"]
    d["PORTE_GRUPO"] = pd.qcut(d["APTOS_2"].rank(method="first"), 5, labels=False) if len(d) >= 5 else 0
d = d[d["APTOS_2"].fillna(0) >= min_apt]
if d.empty:
    st.info("Nada a mostrar com esses filtros.")
    st.stop()


def z_por_grupo(x: pd.Series, g: pd.Series) -> pd.Series:
    med = x.groupby(g).transform("median")
    mad = (x - med).abs().groupby(g).transform("median") * 1.4826
    return (x - med) / mad.replace(0, np.nan)


col = {"Δ margem em votos (impacto absoluto)": "D_MARGEM_VOTOS",
       "Δ margem em p.p. dos válidos (mudança proporcional)": "DPV_MARGEM",
       "Δ margem em p.p. — padronizada no porte (z)": "Z_PORTE"}[medida]
if col == "Z_PORTE":
    d["Z_PORTE"] = z_por_grupo(d["DPV_MARGEM"], d["PORTE_GRUPO"])

mostrar = ["UNIDADE", "APTOS_2", "D_MARGEM_VOTOS", "DPV_MARGEM"] + (["Z_PORTE"] if col == "Z_PORTE" else []) + \
          [c for c in ("LIDER_1", "LIDER_2", "N_INVERSOES") if c in d]
cfgc = {"D_MARGEM_VOTOS": st.column_config.NumberColumn("Δ margem (votos)", format="%+d"),
        "DPV_MARGEM": st.column_config.NumberColumn("Δ margem (p.p. válidos)", format="%+.2f"),
        "Z_PORTE": st.column_config.NumberColumn("z no porte", format="%+.2f"),
        "UNIDADE": nivel}
a, b = st.columns(2)
with a:
    st.markdown("**Maiores mudanças a favor de Lula**")
    st.dataframe(d.nlargest(n, col)[mostrar], hide_index=True, width="stretch", column_config=cfgc)
with b:
    st.markdown("**Maiores mudanças a favor de Flávio**")
    st.dataframe(d.nsmallest(n, col)[mostrar], hide_index=True, width="stretch", column_config=cfgc)

# Inversões de liderança
st.subheader("Inversões de liderança")
if nivel == "Seção":
    inv = d["INVERSAO"].value_counts().rename_axis("Mudança").reset_index(name="Seções")
    peso = d.groupby("INVERSAO")["APTOS_2"].sum()
    inv["Aptos (2º turno)"] = inv["Mudança"].map(peso)
    inv["Δ margem somada"] = inv["Mudança"].map(d.groupby("INVERSAO")["D_MARGEM_VOTOS"].sum())
    st.dataframe(inv, hide_index=True, width="stretch")
else:
    d["MUDOU"] = d["LIDER_1"].notna() & d["LIDER_2"].notna() & (d["LIDER_1"] != d["LIDER_2"])
    st.markdown(f"{P.br(d['MUDOU'].sum())} de {P.br(len(d))} unidades mudaram de líder entre os turnos. "
                f"Seções com inversão dentro delas: {P.br(d['N_INVERSOES'].sum())}.")
    st.dataframe(d[d["MUDOU"]].sort_values("D_MARGEM_VOTOS", key=abs, ascending=False)[mostrar],
                 hide_index=True, width="stretch", column_config=cfgc, height=300)

# Distribuição
fig = px.histogram(d, x=col if col != "D_MARGEM_VOTOS" else "DPV_MARGEM", nbins=80, height=280,
                   color_discrete_sequence=["#5598e7"])
fig.update_layout(margin=dict(l=0, r=0, t=10, b=0), bargap=.05,
                  xaxis_title="Δ margem (p.p. dos válidos)" if col != "Z_PORTE" else "z no porte",
                  yaxis_title="Unidades")
fig.add_vline(x=0, line_color="#888", line_width=1)
st.plotly_chart(fig, width="stretch")
