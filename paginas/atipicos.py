"""Padrões atípicos: seções cuja mudança destoa do esperado para seu perfil e localidade."""

import plotly.express as px
import streamlit as st

import painel as P

P.cabecalho("Padrões atípicos", "Mudanças de margem fora do padrão estatístico local, com fatores possíveis.")
P.faixa_modo_e_gate()
P.seletor_escopo("atp")
P.selo("ASSOCIAÇÃO")
st.info("**Atípico não significa irregular.** Uma seção pode destoar do padrão por razões legítimas: poucos "
        "eleitores (variação aleatória maior), mudança no eleitorado entre turnos, seção de voto em trânsito, "
        "variação forte de comparecimento, perfil do 1º turno muito diferente do entorno ou simples acaso — "
        f"com {P.br(P.resumo_analise().get('q10', {}).get('n_avaliadas', 0))} seções avaliadas, algumas dezenas "
        "de valores extremos são esperadas mesmo sem nenhuma anomalia. Este painel serve para priorizar "
        "verificações, não para concluir.", icon="ℹ️")

with st.expander("Como o padrão esperado é calculado"):
    st.markdown(
        "1. Para cada seção estável, modela-se a Δ margem (p.p. dos válidos) a partir do perfil do 1º turno "
        "(% de Lula, % dos eliminados, % de brancos/nulos, abstenção, log dos aptos) **e do padrão do próprio "
        "município** (efeito fixo; municípios com menos de 5 seções usam a UF).\n"
        "2. O resíduo (observado − esperado) é padronizado por um desvio **robusto** (MAD) calculado só entre "
        "seções do mesmo quintil de tamanho, para comparar seções de porte semelhante.\n"
        f"3. |z| > {P.cfg.LIMIAR_Z_ATIPICO:g} marca a seção como atípica.")

filt, par = P.filtro_sql("s.")
c1, c2 = st.columns(2)
lim = c1.slider("Limiar de |z|", 2.0, 10.0, float(P.cfg.LIMIAR_Z_ATIPICO), .5)
min_val = c2.number_input("Mínimo de votos válidos no 1º turno", 0, 1000, 0, step=25)
d = P.q(f"""SELECT s.CHAVE_SECAO, s.NM_MUNICIPIO, s.NR_ZONA, s.NR_SECAO, s.VALIDOS_1, s.APTOS_2, s.DPV_MARGEM,
                   a.ESPERADO_DPV_MARGEM, a.RESIDUO, a.Z_ROBUSTO, a.FATORES_POSSIVEIS, s.INVERSAO, s.SG_UF, s.CD_MUNICIPIO
            FROM secoes s JOIN atip a USING (CHAVE_SECAO) WHERE {filt} AND s.VALIDOS_1 >= ?""", par + [min_val])
if d.empty:
    st.info("Nenhuma seção avaliada neste escopo.")
    st.stop()
d["ATIPICA"] = d["Z_ROBUSTO"].abs() > lim
k = st.columns(3)
k[0].metric("Seções avaliadas", P.br(len(d)))
k[1].metric("Atípicas", P.br(d["ATIPICA"].sum()))
k[2].metric("% atípicas", f"{d['ATIPICA'].mean() * 100:.2f}%".replace(".", ","))

fig = px.histogram(d, x="Z_ROBUSTO", nbins=120, height=260, color_discrete_sequence=["#5598e7"], log_y=True)
fig.add_vline(x=lim, line_color="#b4521e", line_dash="dot")
fig.add_vline(x=-lim, line_color="#b4521e", line_dash="dot")
fig.update_layout(margin=dict(l=0, r=0, t=10, b=0), xaxis_title="z robusto", yaxis_title="Seções (escala log)",
                  bargap=.02)
st.plotly_chart(fig, width="stretch")

st.markdown("**Seções atípicas** — clique para abrir o detalhe")
at = d[d["ATIPICA"]].sort_values("Z_ROBUSTO", key=abs, ascending=False)
ev = st.dataframe(at.drop(columns=["ATIPICA", "SG_UF", "CD_MUNICIPIO"]), hide_index=True, width="stretch",
                  height=420, on_select="rerun", selection_mode="single-row",
                  column_config={"DPV_MARGEM": st.column_config.NumberColumn("Δ margem obs. (p.p.)", format="%+.2f"),
                                 "ESPERADO_DPV_MARGEM": st.column_config.NumberColumn("esperada (p.p.)", format="%+.2f"),
                                 "RESIDUO": st.column_config.NumberColumn("resíduo", format="%+.2f"),
                                 "Z_ROBUSTO": st.column_config.NumberColumn("z", format="%+.1f"),
                                 "FATORES_POSSIVEIS": st.column_config.TextColumn("Fatores possíveis", width="large")})
if ev.selection.rows:
    s = at.iloc[ev.selection.rows[0]]
    P.ir_para(s["SG_UF"], int(s["CD_MUNICIPIO"]), int(s["NR_ZONA"]), s["CHAVE_SECAO"], pagina="paginas/secao.py")

st.markdown("**Concentração por município** (municípios com mais seções atípicas no escopo)")
g = d.groupby(["SG_UF", "NM_MUNICIPIO"]).agg(Secoes=("CHAVE_SECAO", "size"), Atipicas=("ATIPICA", "sum")).reset_index()
g["% atípicas"] = g["Atipicas"] / g["Secoes"] * 100
st.dataframe(g[g["Atipicas"] > 0].sort_values("Atipicas", ascending=False).head(30), hide_index=True, width="stretch")
