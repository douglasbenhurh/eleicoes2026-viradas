"""Panorama: totais dos dois turnos no escopo atual e próximo nível de detalhe."""

import pandas as pd
import plotly.express as px
import streamlit as st

import painel as P

P.cabecalho("Panorama", "Totais dos dois turnos, mudança de margem, comparecimento, brancos e nulos.")
P.faixa_modo_e_gate()
P.seletor_escopo("pan")

nivel, cols, vals = P.nivel_atual()
a = P.agregado(nivel)
for c_, v_ in zip(cols, vals):
    a = a[a[c_] == v_]
if a.empty:
    st.info("Sem dados para este escopo.")
    st.stop()
r = a.iloc[0]

P.selo("OBSERVADO")
st.caption(f"Somas de TODAS as seções de cada turno (como no resultado oficial): "
           f"{P.br(r['N_SECOES_1T'])} seções no 1º turno, {P.br(r['N_SECOES_2T'])} no 2º; "
           f"{P.br(r['N_PAREADAS'])} presentes nos dois turnos.")

k = st.columns(4)
k[0].metric("Lula — 2º turno", P.br(r["LULA_2"]), f"{P.br(r['D_LULA'], sinal=True)} votos vs 1º turno", delta_color="off")
k[1].metric("Flávio — 2º turno", P.br(r["FLAVIO_2"]), f"{P.br(r['D_FLAVIO'], sinal=True)} votos vs 1º turno", delta_color="off")
k[2].metric("Margem Lula − Flávio (2º)", P.br(r["MARGEM_VOTOS_2"], sinal=True),
            f"{P.br(r['D_MARGEM_VOTOS'], sinal=True)} votos vs 1º turno", delta_color="off")
k[3].metric("Margem nos válidos (2º)", P.pct(r["PV_LULA_2"] - r["PV_FLAVIO_2"], sinal=True),
            f"{P.br(r['DPV_MARGEM'], 2, sinal=True)} p.p. vs 1º turno", delta_color="off")
k = st.columns(4)
k[0].metric("Comparecimento (% aptos)", P.pct(r["PA_COMPARECIMENTO_2"]),
            f"{P.br(r['PA_COMPARECIMENTO_2'] - r['PA_COMPARECIMENTO_1'], 2, sinal=True)} p.p.", delta_color="off")
k[1].metric("Abstenções", P.br(r["ABSTENCOES_2"]), f"{P.br(r['D_ABSTENCOES'], sinal=True)}", delta_color="off")
k[2].metric("Brancos", P.br(r["BRANCOS_2"]), f"{P.br(r['D_BRANCOS'], sinal=True)}", delta_color="off")
_z = lambda x: 0 if x is None or pd.isna(x) else x
inv = lambda t: r[f"NULOS_{t}"] + _z(r.get(f"NULOS_TEC_{t}")) + r[f"ANULADOS_{t}"]
k[3].metric("Nulos (+ técnicos e anulados)", P.br(inv(2)), f"{P.br(inv(2) - inv(1), sinal=True)}", delta_color="off")

# Comparação 1T x 2T por categoria (sobre os aptos de cada turno)
cat = pd.DataFrame({
    "Categoria": ["Lula", "Flávio", "Eliminados no 1º turno", "Brancos", "Nulos (todos)", "Abstenção"] * 2,
    "Turno": ["1º turno"] * 6 + ["2º turno"] * 6,
    "Eleitores": [r["LULA_1"], r["FLAVIO_1"], r["OUTROS_1"], r["BRANCOS_1"], inv(1),
                  r["ABSTENCOES_1"], r["LULA_2"], r["FLAVIO_2"], r["OUTROS_2"] or 0, r["BRANCOS_2"],
                  inv(2), r["ABSTENCOES_2"]]})
cat["% dos aptos"] = cat["Eleitores"] / cat["Turno"].map({"1º turno": r["APTOS_1"], "2º turno": r["APTOS_2"]}) * 100
fig = px.bar(cat, x="Categoria", y="% dos aptos", color="Turno", barmode="group",
             color_discrete_map={"1º turno": "#86b6ef", "2º turno": "#1c5cab"},
             hover_data={"Eleitores": ":,.0f", "% dos aptos": ":.2f"}, height=360)
fig.update_layout(margin=dict(l=0, r=0, t=10, b=0), legend_title_text="", yaxis_ticksuffix="%",
                  legend=dict(orientation="h", y=1.08), bargap=.25, bargroupgap=.08)
fig.update_traces(marker_line_width=0)
st.plotly_chart(fig, width="stretch")
st.caption("Denominador: eleitores aptos de cada turno. Votos de cada categoria divididos pelos aptos.")

# Próximo nível
prox = {"brasil": ("uf", "Estados"), "uf": ("municipio", "Municípios"),
        "municipio": ("zona", "Zonas eleitorais"), "zona": (None, "Seções")}[nivel]
st.subheader(f"{prox[1]} — clique em uma linha para descer de nível")
if prox[0]:
    filhos = P.agregado(prox[0])
    for c_, v_ in zip(cols, vals):
        filhos = filhos[filhos[c_] == v_]
    rot = {"uf": "SG_UF", "municipio": "NM_MUNICIPIO", "zona": "NR_ZONA"}[prox[0]]
    tab = filhos[[rot, "APTOS_2", "LULA_1", "LULA_2", "FLAVIO_1", "FLAVIO_2", "D_MARGEM_VOTOS", "DPV_MARGEM",
                  "PART_DM_NACIONAL_PCT", "N_INVERSOES", "N_SECOES"]].sort_values("D_MARGEM_VOTOS", ascending=False)
else:
    filt, par = P.filtro_sql()
    tab = P.q(f"""SELECT CHAVE_SECAO, NR_SECAO, NM_LOCAL_VOTACAO, STATUS_PAREAMENTO, APTOS_2, LULA_1, LULA_2,
                         FLAVIO_1, FLAVIO_2, D_MARGEM_VOTOS, DPV_MARGEM, PART_DM_NACIONAL_PCT, INVERSAO
                  FROM secoes WHERE {filt} ORDER BY NR_SECAO""", par)
ev = st.dataframe(tab, hide_index=True, width="stretch", height=420, on_select="rerun",
                  selection_mode="single-row",
                  column_config={"D_MARGEM_VOTOS": st.column_config.NumberColumn("Δ margem (votos)", format="%+d"),
                                 "DPV_MARGEM": st.column_config.NumberColumn("Δ margem (p.p. válidos)", format="%+.2f"),
                                 "PART_DM_NACIONAL_PCT": st.column_config.NumberColumn(
                                     "% da Δ margem nacional", format="%+.4f")})
if ev.selection.rows:
    linha = tab.iloc[ev.selection.rows[0]]
    e = P.escopo()
    if prox[0] == "uf":
        P.ir_para(linha["SG_UF"])
    elif prox[0] == "municipio":
        P.ir_para(e["uf"], int(filhos.loc[linha.name, "CD_MUNICIPIO"]))
    elif prox[0] == "zona":
        P.ir_para(e["uf"], e["mun"], int(linha["NR_ZONA"]))
    else:
        P.ir_para(e["uf"], e["mun"], e["zona"], linha["CHAVE_SECAO"], pagina="paginas/secao.py")
