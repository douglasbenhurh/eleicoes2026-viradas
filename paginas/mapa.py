"""Mapa territorial por município, com descida para zonas, locais e seções."""

import numpy as np
import pandas as pd
import plotly.express as px
import streamlit as st

import painel as P

P.cabecalho("Mapa territorial", "Clique em um município para ver zonas, locais de votação e seções.")
P.faixa_modo_e_gate()
P.selo("OBSERVADO")

METRICAS = {
    "Mudança da margem Lula − Flávio (votos)": ("D_MARGEM_VOTOS", P.ESCALA_MARGEM, "+,.0f", "vermelho = pró-Lula · azul = pró-Flávio"),
    "Mudança da margem (p.p. dos válidos)": ("DPV_MARGEM", P.ESCALA_MARGEM, "+.2f", "vermelho = pró-Lula · azul = pró-Flávio"),
    "Crescimento de Lula (votos)": ("D_LULA", P.ESCALA_VARIACAO, "+,.0f", "laranja = cresceu · verde = caiu"),
    "Crescimento de Lula (p.p. dos aptos)": ("DPA_LULA", P.ESCALA_VARIACAO, "+.2f", "laranja = cresceu · verde = caiu"),
    "Crescimento de Flávio (votos)": ("D_FLAVIO", P.ESCALA_VARIACAO, "+,.0f", "laranja = cresceu · verde = caiu"),
    "Crescimento de Flávio (p.p. dos aptos)": ("DPA_FLAVIO", P.ESCALA_VARIACAO, "+.2f", "laranja = cresceu · verde = caiu"),
    "Mudança do comparecimento (votantes)": ("D_COMPARECIMENTO", P.ESCALA_VARIACAO, "+,.0f", "laranja = mais votantes · verde = menos"),
    "Mudança do comparecimento (p.p. dos aptos)": ("D_PA_COMPARECIMENTO", P.ESCALA_VARIACAO, "+.2f", "laranja = mais votantes · verde = menos"),
    "Variação de brancos + nulos (votos)": ("D_INVALIDOS", P.ESCALA_VARIACAO, "+,.0f", "laranja = aumentou · verde = caiu"),
    "Variação de brancos + nulos (p.p. do comparecimento)": ("DPC_INVALIDOS", P.ESCALA_VARIACAO, "+.2f", "laranja = aumentou · verde = caiu"),
}

e = P.escopo()
mun = P.agregado("municipio").copy()
mun["D_PA_COMPARECIMENTO"] = mun["PA_COMPARECIMENTO_2"] - mun["PA_COMPARECIMENTO_1"]
mun = mun[~mun["SG_UF"].isin(P.cfg.UFS_EXCLUIR_MAPA)]
mun["MUNICIPIO_UF"] = mun["NM_MUNICIPIO"].astype(str).str.title() + " (" + mun["SG_UF"] + ")"

c1, c2, c3, c4 = st.columns([3, 1.4, 2, 1.4])
rotulo = c1.selectbox("Métrica", list(METRICAS))
ufs = ["Brasil"] + sorted(mun["SG_UF"].unique())
uf = c2.selectbox("Estado", ufs, index=ufs.index(e["uf"]) if e["uf"] in ufs else 0)
portes = sorted(mun["PORTE"].dropna().unique())
f_porte = c3.multiselect("Porte (eleitores aptos)", portes, placeholder="Todos")
min_apt = c4.number_input("Eleitorado mínimo", 0, 10_000_000, 0, step=1000)

col, escala, fmt, legenda = METRICAS[rotulo]
d = mun if uf == "Brasil" else mun[mun["SG_UF"] == uf]
if uf != "Brasil" and uf != e["uf"]:
    P.ir_para(uf)
if f_porte:
    d = d[d["PORTE"].isin(f_porte)]
d = d[d["APTOS_2"].fillna(0) >= min_apt]

gj = P.geojson()
if gj is None or d["CD_IBGE"].isna().all():
    st.warning("Malha municipal indisponível (rode o pipeline com internet). Use as tabelas abaixo.")
else:
    ids = set(d["CD_IBGE"].dropna().astype(str))
    malha = {"type": "FeatureCollection", "features": [f for f in gj["features"] if f["id"] in ids]}
    lim = P.limite_simetrico(d[col])
    fig = px.choropleth_map(
        d, geojson=malha, locations="CD_IBGE", color=col, color_continuous_scale=escala,
        range_color=(-lim, lim), map_style=P.cfg.MAP_STYLE, opacity=.9, height=620,
        center={"lat": d["LAT"].mean(), "lon": d["LON"].mean()}, zoom=3.3 if uf == "Brasil" else 5,
        hover_name="MUNICIPIO_UF",
        hover_data={"CD_IBGE": False, "PORTE": True, "LULA_1": ":,.0f", "LULA_2": ":,.0f", "FLAVIO_1": ":,.0f",
                    "FLAVIO_2": ":,.0f", "D_MARGEM_VOTOS": ":+,.0f", "DPV_MARGEM": ":+.2f", col: f":{fmt}"})
    fig.update_traces(marker_line_width=.15, marker_line_color="#ffffff")
    fig.update_layout(margin=dict(l=0, r=0, t=0, b=0), coloraxis_colorbar=dict(title="", tickformat=fmt))
    st.caption(f"{legenda} · escala cortada no percentil 98 (simétrica em zero); valor exato no hover.")
    ev = st.plotly_chart(fig, width="stretch", on_select="rerun", selection_mode="points", key="mapa_mun")
    pts = (ev or {}).get("selection", {}).get("points", []) if isinstance(ev, dict) else ev.selection.points
    if pts:
        loc = str(pts[0].get("location"))
        alvo = d[d["CD_IBGE"].astype(str) == loc]
        if len(alvo):
            P.ir_para(alvo["SG_UF"].iloc[0], int(alvo["CD_MUNICIPIO"].iloc[0]))

# ---------------- Município selecionado: zonas, locais e seções
e = P.escopo()
if e["mun"] is None:
    st.info("Clique em um município no mapa (ou escolha abaixo) para ver zonas e seções.")
    opc = d.sort_values("MUNICIPIO_UF")
    escolha = st.selectbox("Ir para o município", [None] + opc["CD_MUNICIPIO"].tolist(),
                           format_func=lambda x: "—" if x is None else
                           opc.loc[opc["CD_MUNICIPIO"] == x, "MUNICIPIO_UF"].iloc[0])
    if escolha is not None:
        P.ir_para(opc.loc[opc["CD_MUNICIPIO"] == escolha, "SG_UF"].iloc[0], int(escolha))
    st.stop()

nome = P.nome_municipio(e["uf"], e["mun"])
st.subheader(f"{nome} ({e['uf']})")
z = P.agregado("zona")
z = z[(z["SG_UF"] == e["uf"]) & (z["CD_MUNICIPIO"] == e["mun"])]
st.markdown("**Zonas eleitorais** — clique para filtrar as seções")
evz = st.dataframe(z[["NR_ZONA", "N_SECOES", "APTOS_2", "D_LULA", "D_FLAVIO", "D_MARGEM_VOTOS", "DPV_MARGEM",
                      "N_INVERSOES", "PART_DM_NACIONAL_PCT"]].sort_values("NR_ZONA"),
                   hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row",
                   column_config={"DPV_MARGEM": st.column_config.NumberColumn("Δ margem p.p. válidos", format="%+.2f"),
                                  "PART_DM_NACIONAL_PCT": st.column_config.NumberColumn("% Δ margem nacional", format="%+.4f")})
if evz.selection.rows:
    zona = int(z.sort_values("NR_ZONA").iloc[evz.selection.rows[0]]["NR_ZONA"])
    if zona != e["zona"]:
        P.ir_para(e["uf"], e["mun"], zona)

# Locais de votação com coordenadas OFICIAIS (cadastro do TSE), se disponíveis
filt, par = P.filtro_sql()
loc = P.q(f"""SELECT NR_ZONA, NR_LOCAL_VOTACAO, any_value(NM_LOCAL_VOTACAO) AS LOCAL, any_value(LAT_LOCAL) AS LAT,
                     any_value(LON_LOCAL) AS LON, count(*) AS SECOES, sum(CONTRIB_MARGEM) AS D_MARGEM_VOTOS,
                     sum(APTOS_2) AS APTOS_2
              FROM secoes WHERE {filt} GROUP BY ALL""", par)
loc_geo = loc.dropna(subset=["LAT", "LON"])
if len(loc_geo):
    st.markdown("**Locais de votação** — posição informada no cadastro de locais do TSE "
                "(coordenada do prédio, não da urna; precisão depende do cadastro). "
                f"{len(loc_geo)} de {len(loc)} locais têm coordenada.")
    lim = P.limite_simetrico(loc_geo["D_MARGEM_VOTOS"])
    f2 = px.scatter_map(loc_geo, lat="LAT", lon="LON", color="D_MARGEM_VOTOS", size="APTOS_2", size_max=18,
                        color_continuous_scale=P.ESCALA_MARGEM, range_color=(-lim, lim), hover_name="LOCAL",
                        hover_data={"SECOES": True, "D_MARGEM_VOTOS": ":+,.0f", "LAT": False, "LON": False},
                        map_style=P.cfg.MAP_STYLE, zoom=10, height=420)
    f2.update_layout(margin=dict(l=0, r=0, t=0, b=0), coloraxis_colorbar=dict(title="Δ margem"))
    st.plotly_chart(f2, width="stretch")
else:
    st.caption("Sem coordenadas oficiais de locais de votação nesta base — zonas e seções são "
               "mostradas em tabelas (nenhuma posição é inventada).")

st.markdown("**Seções** do escopo — clique para abrir o detalhe")
sec = P.q(f"""SELECT CHAVE_SECAO, NR_ZONA, NR_SECAO, NM_LOCAL_VOTACAO, STATUS_PAREAMENTO, APTOS_2,
                     LULA_1, LULA_2, FLAVIO_1, FLAVIO_2, D_MARGEM_VOTOS, DPV_MARGEM, INVERSAO
              FROM secoes WHERE {filt} ORDER BY NR_ZONA, NR_SECAO""", par)
evs = st.dataframe(sec, hide_index=True, width="stretch", height=380, on_select="rerun",
                   selection_mode="single-row")
if evs.selection.rows:
    P.ir_para(e["uf"], e["mun"], e["zona"], sec.iloc[evs.selection.rows[0]]["CHAVE_SECAO"], pagina="paginas/secao.py")
