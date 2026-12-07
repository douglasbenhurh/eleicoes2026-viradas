"""Origem potencial dos votos: contabilidade exata, associações e estimativas de migração."""

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

import painel as P

P.cabecalho("Origem potencial dos votos",
            "Como o crescimento de Lula e de Flávio se relaciona com eliminados, brancos/nulos e abstenção.")
P.faixa_modo_e_gate()
P.seletor_escopo("ori")
nivel, cols, vals = P.nivel_atual()
a = P.agregado(nivel)
for c_, v_ in zip(cols, vals):
    a = a[a[c_] == v_]
r = a.iloc[0]
nomes = P.nomes_candidatos()

tA, tB, tC = st.tabs(["A · Contabilidade exata", "B · Evidências territoriais", "C · Estimativas de migração"])

# =====================================================================================
with tA:
    P.selo("CONTÁBIL")
    _z = lambda x: 0 if x is None or pd.isna(x) else x
    outros2 = r["OUTROS_2"] if pd.notna(r["OUTROS_2"]) else 0
    esp = (r["ESP_DESC_2"] or 0) - (r["ESP_DESC_1"] or 0)
    termos = [("Eliminados (1T)", r["OUTROS_1"]), ("Não finalistas (2T)", -outros2),
              ("Δ comparecimento", r["D_COMPARECIMENTO"]), ("− Δ brancos", -r["D_BRANCOS"]),
              ("− Δ nulos", -r["D_NULOS"]),
              ("− Δ nulos técnicos", -(_z(r.get("NULOS_TEC_2")) - _z(r.get("NULOS_TEC_1")))),
              ("− Δ anulados", -r["D_ANULADOS"]),
              ("− Δ outros especiais", -esp)]
    termos = [(t, float(v) + 0.0) for t, v in termos]  # evita "-0"
    soma = r["D_LULA"] + r["D_FLAVIO"]
    resid = soma - sum(v for _, v in termos)
    if resid:  # votos (arquivo de votação) e comparecimento (detalhe) não fecham: mostrar, não esconder
        termos.append(("Resíduo entre arquivos", float(resid)))
    st.markdown(
        f"**Equação de reconciliação ({'Brasil' if nivel == 'brasil' else nivel}):**\n\n"
        f"Δ Lula + Δ Flávio = Eliminados(1T) − Não finalistas(2T) + Δ Comparecimento − Δ Brancos − Δ Nulos − Δ Nulos técnicos − Δ Anulados\n\n"
        f"{P.br(r['D_LULA'], sinal=True)} + {P.br(r['D_FLAVIO'], sinal=True)} = "
        + " ".join(f"{'+' if v >= 0 else '−'} {P.br(abs(v))}" for t, v in termos if not t.startswith("Resíduo"))
        + f"  → resíduo **{P.br(resid)}**\n\n"
        "Votos de cada categoria vêm do arquivo de *votação por seção*; o comparecimento vem do arquivo de "
        "*detalhe da apuração*. Resíduo zero significa que as duas fontes oficiais fecham entre si. "
        "Nulos técnicos = votos em candidatura sem validade oficial (não entram nos válidos).")
    fig = go.Figure(go.Waterfall(
        orientation="v", measure=["relative"] * len(termos) + ["total"],
        x=[t for t, _ in termos] + ["Δ Lula + Δ Flávio"], y=[v for _, v in termos] + [soma],
        connector={"line": {"color": "#c3c2b7", "width": 1}},
        increasing={"marker": {"color": "#eb6834"}}, decreasing={"marker": {"color": "#1baf7a"}},
        totals={"marker": {"color": "#52514e"}},
        text=[P.br(v, sinal=True) for _, v in termos] + [P.br(soma, sinal=True)], textposition="outside"))
    fig.update_layout(height=420, margin=dict(l=0, r=0, t=20, b=0), yaxis_title="Votos", showlegend=False)
    st.plotly_chart(fig, width="stretch")
    st.markdown(
        f"Divisão do crescimento conjunto: **Lula {P.br(r['D_LULA'], sinal=True)}** e "
        f"**Flávio {P.br(r['D_FLAVIO'], sinal=True)}** — diferença {P.br(r['D_MARGEM_VOTOS'], sinal=True)} votos.\n\n"
        f"Comparecimento: Δ aptos {P.br(r['D_APTOS'], sinal=True)} − Δ abstenções {P.br(r['D_ABSTENCOES'], sinal=True)} "
        f"= Δ comparecimento {P.br(r['D_COMPARECIMENTO'], sinal=True)} "
        f"(resíduo {P.br(r['D_COMPARECIMENTO'] - (r['D_APTOS'] - r['D_ABSTENCOES']))}; "
        f"votos totais × comparecimento: {P.br(r['D_VOTOS_TOTAL'] - r['D_COMPARECIMENTO'], sinal=True)}).")
    st.info("A identidade mostra **quanto** cada categoria variou e que os saldos fecham exatamente. "
            "Ela **não** diz que os votos dos eliminados foram para Lula ou para Flávio: o mesmo saldo é "
            "compatível com muitas trocas individuais diferentes (inclusive eleitores que trocaram entre os "
            "finalistas, ou que votaram em um turno e se abstiveram no outro).")

    filt, par = P.filtro_sql()
    cob = P.q(f"""SELECT STATUS_PAREAMENTO AS Pareamento, count(*) AS Seções,
                         sum(coalesce(LULA_2,0)) - sum(coalesce(LULA_1,0)) AS "Δ Lula",
                         sum(coalesce(FLAVIO_2,0)) - sum(coalesce(FLAVIO_1,0)) AS "Δ Flávio",
                         sum(CONTRIB_MARGEM) AS "Δ margem"
                  FROM secoes WHERE {filt} GROUP BY 1 ORDER BY 1""", par)
    st.markdown("**Cobertura:** quanto dos saldos vem de seções presentes nos dois turnos e quanto de "
                "seções presentes em um só (agregadas, criadas etc.).")
    st.dataframe(cob, hide_index=True, width="stretch")

# =====================================================================================
with tB:
    P.selo("ASSOCIAÇÃO")
    st.caption("Base: seções pareadas, sem inconsistências e com eleitorado estável (variação de aptos ≤ "
               f"{P.cfg.LIMIAR_ELEITORADO_ESTAVEL:.0%}), fora do exterior. Unidades: pontos percentuais dos aptos. "
               "Associações entre territórios não revelam o comportamento de eleitores individuais "
               "(falácia ecológica) e não são causais.")
    corr = P.analise("origem_correlacoes")
    reg = P.analise("origem_regressoes")
    if corr.empty:
        st.info("Análises não disponíveis (rode o pipeline completo).")
    else:
        esc = P.escopo()["uf"] or "Brasil"
        cc = corr[corr["ESCOPO"] == esc]
        if cc.empty:
            cc, esc = corr[corr["ESCOPO"] == "Brasil"], "Brasil"
        piv = cc.pivot(index="X", columns="Y", values="CORR")
        # Escala neutra (violeta–cinza–verde-água): correlação não tem lado político
        neutra = [[0, "#3b2c8f"], [.25, "#9085e9"], [.5, P.NEUTRO], [.75, "#4fc59b"], [1, "#0b5e43"]]
        fig = px.imshow(piv, color_continuous_scale=neutra, zmin=-1, zmax=1, text_auto=".2f",
                        aspect="auto", height=300)
        fig.update_layout(margin=dict(l=0, r=0, t=30, b=0), title=f"Correlação ponderada pelos aptos — {esc}",
                          coloraxis_colorbar=dict(title=""), xaxis_title="", yaxis_title="")
        st.plotly_chart(fig, width="stretch")

        st.markdown("**Regressões com controles — Brasil** (todas as seções estáveis do país, independentemente "
                    "do escopo selecionado) — coeficiente = variação média de Y (p.p.) para cada 1 p.p. "
                    "a mais de X, mantendo as demais variáveis constantes. IC de 95% com erros agrupados por município.")
        c1, c2 = st.columns(2)
        y = c1.selectbox("Variável resposta", reg["Y"].unique())
        mod = c2.selectbox("Modelo", reg["MODELO"].unique(), index=len(reg["MODELO"].unique()) - 1)
        rr = reg[(reg["Y"] == y) & (reg["MODELO"] == mod)]
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=rr["COEF"], y=rr["X"], mode="markers", marker=dict(size=9, color="#5b46c9"),
                                 error_x=dict(type="data", symmetric=False, array=rr["IC_SUP"] - rr["COEF"],
                                              arrayminus=rr["COEF"] - rr["IC_INF"], color="#9085e9", thickness=2),
                                 hovertemplate="%{y}: %{x:.3f}<extra></extra>"))
        fig.add_vline(x=0, line_color="#888", line_width=1)
        fig.update_layout(height=320, margin=dict(l=0, r=0, t=10, b=0), xaxis_title="Coeficiente")
        st.plotly_chart(fig, width="stretch")
        st.caption(f"R² (dentro dos grupos de efeito fixo): {rr['R2_WITHIN'].iloc[0]:.3f} · N = {P.br(rr['N'].iloc[0])} seções. "
                   "Variáveis de mudança (Δ abstenção, Δ brancos/nulos) ocorrem ao mesmo tempo que Y — o "
                   "coeficiente descreve co-movimento, não efeito.")

        q7 = P.analise("q7_eliminados")
        if len(q7):
            q7 = q7[q7["ESCOPO"] == (esc if esc in set(q7["ESCOPO"]) else "Brasil")]
            st.markdown(f"**Locais onde os eliminados foram fortes no 1º turno — {q7['ESCOPO'].iloc[0]}** "
                        "(quintis nacionais da participação do eliminado nos válidos; 5 = mais forte)")
            el = st.selectbox("Eliminado", q7["ELIMINADO"].unique())
            d7 = q7[q7["ELIMINADO"] == el].melt(id_vars="QUINTIL", value_vars=["D_LULA_SOBRE_ELIMINADOS",
                                                                              "D_FLAVIO_SOBRE_ELIMINADOS"],
                                                var_name="Série", value_name="Razão")
            d7["Série"] = d7["Série"].map({"D_LULA_SOBRE_ELIMINADOS": "Δ Lula ÷ votos dos eliminados",
                                           "D_FLAVIO_SOBRE_ELIMINADOS": "Δ Flávio ÷ votos dos eliminados"})
            fig = px.bar(d7, x="QUINTIL", y="Razão", color="Série", barmode="group", height=300,
                         color_discrete_map={"Δ Lula ÷ votos dos eliminados": P.COR_LULA,
                                             "Δ Flávio ÷ votos dos eliminados": P.COR_FLAVIO})
            fig.update_layout(margin=dict(l=0, r=0, t=10, b=0), legend=dict(orientation="h", y=1.1), legend_title="",
                              xaxis_title="Quintil de força do eliminado no 1º turno", bargap=.25)
            st.plotly_chart(fig, width="stretch")
            st.dataframe(q7[q7["ELIMINADO"] == el], hide_index=True, width="stretch")

        f5 = P.analise("q5_abstencao_faixas")
        if len(f5):
            st.markdown("**Variação da abstenção × desempenho — Brasil** (decis nacionais da variação da abstenção, "
                        "em p.p. dos aptos; seções estáveis)")
            d5 = f5.melt(id_vars="D_ABST_PP_MEDIA", value_vars=["D_LULA_PP_APTOS", "D_FLAVIO_PP_APTOS"],
                         var_name="Série", value_name="p.p. dos aptos")
            d5["Série"] = d5["Série"].map({"D_LULA_PP_APTOS": "Δ Lula", "D_FLAVIO_PP_APTOS": "Δ Flávio"})
            fig = px.line(d5, x="D_ABST_PP_MEDIA", y="p.p. dos aptos", color="Série", markers=True, height=300,
                          color_discrete_map={"Δ Lula": P.COR_LULA, "Δ Flávio": P.COR_FLAVIO})
            fig.update_traces(line_width=2, marker_size=8)
            fig.update_layout(margin=dict(l=0, r=0, t=10, b=0), xaxis_title="Δ abstenção média do decil (p.p.)",
                              legend_title="", legend=dict(orientation="h", y=1.1))
            st.plotly_chart(fig, width="stretch")

# =====================================================================================
with tC:
    P.selo("ESTIMATIVA")
    st.error("**Estimativas de modelo — não são fatos.** O voto é secreto; nenhum arquivo do TSE diz como uma "
             "pessoa votou nos dois turnos. A matriz abaixo é a transição MÉDIA mais compatível com as variações "
             "entre seções, sob a hipótese de que ela é igual em todas as seções. Se o comportamento varia com o "
             "perfil do local, a estimativa é viesada. Use os intervalos, os limites e os testes de sensibilidade.",
             icon="⚠️")
    mat = P.analise("inferencia_matriz")
    if mat.empty:
        st.info("Estimativas não disponíveis.")
        st.stop()
    cen = st.selectbox("Cenário", mat["CENARIO"].unique())
    m = mat[mat["CENARIO"] == cen].copy()
    destinos = {"LULA": "Lula", "FLAVIO": "Flávio", "BRANCO_NULO": "Branco/nulo", "ABSTENCAO": "Abstenção"}
    origens = {"LULA": "Lula", "FLAVIO": "Flávio", "BRANCO_NULO": "Branco/nulo", "ABSTENCAO": "Abstenção",
               "DEMAIS_ELIMINADOS": "Demais eliminados"}
    m["Origem (1º turno)"] = m["ORIGEM_ROTULO"].map(lambda x: origens.get(x, str(x).title())) \
        if "ORIGEM_ROTULO" in m else m["ORIGEM_1T"]
    m["Destino (2º turno)"] = m["DESTINO_2T"].map(destinos)
    piv = m.pivot(index="Origem (1º turno)", columns="Destino (2º turno)", values="FRACAO")[list(destinos.values())]
    piv = piv.reindex(m["Origem (1º turno)"].drop_duplicates())
    if "FRACAO_IC_INF" in m and m["FRACAO_IC_INF"].notna().any():
        txt = m.assign(t=lambda x: (x["FRACAO"] * 100).round(0).astype(int).astype(str) + "%<br>("
                       + (x["FRACAO_IC_INF"] * 100).round(0).astype("Int64").astype(str) + "–"
                       + (x["FRACAO_IC_SUP"] * 100).round(0).astype("Int64").astype(str) + ")") \
            .pivot(index="Origem (1º turno)", columns="Destino (2º turno)", values="t")[list(destinos.values())] \
            .reindex(piv.index)
    else:
        txt = (piv * 100).round(0).astype(int).astype(str) + "%"
    azul = [[0, "#f0efec"], [.25, "#b7d3f6"], [.5, "#6da7ec"], [.75, "#256abf"], [1, "#0d366b"]]
    fig = go.Figure(go.Heatmap(z=piv.values, x=piv.columns, y=piv.index, colorscale=azul, zmin=0, zmax=1,
                               text=txt.values, texttemplate="%{text}", hovertemplate="%{y} → %{x}: %{z:.1%}<extra></extra>",
                               colorbar=dict(title="Fração", tickformat=".0%")))
    fig.update_layout(height=60 + 46 * len(piv), margin=dict(l=0, r=0, t=10, b=0), yaxis_autorange="reversed")
    st.plotly_chart(fig, width="stretch")
    st.caption("Recorte: Brasil, somente seções estáveis (pareadas, sem inconsistências, aptos com variação ≤ 2%); "
               "ELEITORES_ESTIMADOS refere-se a esse recorte, não ao total do país. Células estimadas exatamente em 0 "
               "ou 1 tendem a ter intervalo degenerado (ex.: 0–0): isso reflete a restrição do modelo, não precisão. "
               "Cada linha soma 100%: fração estimada dos eleitores daquela categoria no 1º turno que estava em cada "
               "categoria no 2º. Entre parênteses, intervalo de 95% por bootstrap (reamostragem de municípios).")

    tab = m[["Origem (1º turno)", "Destino (2º turno)", "FRACAO", "FRACAO_IC_INF", "FRACAO_IC_SUP",
             "ELEITORES_ESTIMADOS", "ELEITORES_IC_INF", "ELEITORES_IC_SUP", "LIMITE_DD_INF", "LIMITE_DD_SUP"]] \
        if "LIMITE_DD_INF" in m else m
    st.dataframe(tab, hide_index=True, width="stretch", column_config={
        c: st.column_config.NumberColumn(c, format="%.3f") for c in ("FRACAO", "FRACAO_IC_INF", "FRACAO_IC_SUP",
                                                                    "LIMITE_DD_INF", "LIMITE_DD_SUP")} | {
        c: st.column_config.NumberColumn(c, format="%d") for c in ("ELEITORES_ESTIMADOS", "ELEITORES_IC_INF",
                                                                  "ELEITORES_IC_SUP")})
    st.caption("LIMITE_DD = limites determinísticos de Duncan–Davis: o intervalo de frações possível SEM nenhuma "
               "hipótese de modelo, dado só o que se observa em cada seção. Quando é largo (ex.: 0 a 1), os dados "
               "sozinhos não determinam o fluxo e o número pontual depende inteiramente do modelo.")

    st.markdown("**Sensibilidade** — o mesmo fluxo estimado sob hipóteses diferentes")
    pares = mat[["ORIGEM_1T", "DESTINO_2T"]].drop_duplicates()
    rot_or = mat.drop_duplicates("ORIGEM_1T").set_index("ORIGEM_1T")["ORIGEM_ROTULO"].to_dict() \
        if "ORIGEM_ROTULO" in mat else {}
    o = st.selectbox("Origem", mat["ORIGEM_1T"].unique(), format_func=lambda x: origens.get(rot_or.get(x, x),
                                                                                           str(rot_or.get(x, x)).title()))
    sens = mat[mat["ORIGEM_1T"] == o].copy()
    sens["Destino"] = sens["DESTINO_2T"].map(destinos)
    fig = px.scatter(sens, x="FRACAO", y="CENARIO", color="Destino", height=320,
                     error_x=sens["FRACAO_IC_SUP"] - sens["FRACAO"] if "FRACAO_IC_SUP" in sens else None,
                     error_x_minus=sens["FRACAO"] - sens["FRACAO_IC_INF"] if "FRACAO_IC_INF" in sens else None,
                     color_discrete_map={"Lula": P.COR_LULA, "Flávio": P.COR_FLAVIO, "Branco/nulo": "#eda100",
                                         "Abstenção": "#52514e"})
    fig.update_traces(marker_size=9)
    fig.update_layout(margin=dict(l=0, r=0, t=10, b=0), xaxis_tickformat=".0%", xaxis_range=[0, 1],
                      yaxis_title="", legend_title="")
    st.plotly_chart(fig, width="stretch")

    uf_tab = P.analise("inferencia_por_uf")
    if len(uf_tab):
        st.markdown("**Heterogeneidade entre estados** (estimativa separada por UF, sem bootstrap)")
        d = st.selectbox("Destino", list(destinos), format_func=destinos.get, index=0)
        u = uf_tab[(uf_tab["ORIGEM_1T"] == o) & (uf_tab["DESTINO_2T"] == d)].sort_values("FRACAO")
        fig = px.bar(u, x="FRACAO", y="SG_UF", orientation="h", height=max(300, 18 * len(u)),
                     color_discrete_sequence=["#5598e7"], hover_data={"N_SECOES": True, "R2_LULA": ":.2f"})
        fig.update_layout(margin=dict(l=0, r=0, t=10, b=0), xaxis_tickformat=".0%", xaxis_range=[0, 1],
                          yaxis_title="", bargap=.2)
        st.plotly_chart(fig, width="stretch")
        st.caption("Grande variação entre UFs indica que a hipótese de matriz homogênea é frágil no agregado nacional.")

    diag = P.resumo_analise().get("inferencia", {}).get("diagnosticos", {})
    if diag:
        st.markdown("**Diagnósticos do ajuste**")
        linhas_d, cob = [], None
        for k, v in diag.items():
            if "r2" not in v:   # cenário de soma por UF: só cobertura
                cob = (f"Soma das estimativas por UF: cobre {v.get('cobertura_secoes', 0):.1%} das seções do recorte; "
                       f"UFs estimadas em grupo: {', '.join(v.get('ufs_agrupadas', [])) or 'nenhuma'}.")
                continue
            linhas_d.append({"Cenário": k, "Seções": v["n_secoes"], "Municípios": v["n_municipios"],
                             "Convergiu": "sim" if v.get("convergiu", True) else "NÃO",
                             "Réplicas bootstrap válidas": v.get("bootstrap_validas"),
                             "Réplicas descartadas": v.get("bootstrap_falhas"),
                             "Parâmetros no limite (0 ou 1)": v["n_no_limite"],
                             **{f"R² {destinos.get(kk, kk)}": vv for kk, vv in v["r2"].items()}})
        st.dataframe(pd.DataFrame(linhas_d), hide_index=True, width="stretch")
        if cob:
            st.caption(cob)
        st.caption("Muitos parâmetros no limite 0 ou 1 indicam que a restrição está 'segurando' o modelo — "
                   "sinal de identificação fraca para essas células.")
