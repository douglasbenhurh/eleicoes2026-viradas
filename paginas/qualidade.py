"""Relatório de qualidade e auditoria da base (sempre visível, mesmo com a base reprovada)."""

import pandas as pd
import streamlit as st

import painel as P

P.cabecalho("Qualidade dos dados", "Auditoria automática: cobertura, divergências, duplicidades e reconciliação.")
q = P.faixa_modo_e_gate(exigir_aprovado=False)
cor = {"APROVADO": "success", "APROVADO COM RESSALVAS": "warning", "REPROVADO": "error"}.get(q["status"], "info")
getattr(st, cor)(f"**Status da auditoria: {q['status']}**")

itens = pd.DataFrame(q.get("itens", []))
if len(itens):
    resumo = itens.groupby(["grupo", "nivel"]).size().unstack(fill_value=0)
    st.dataframe(resumo, width="stretch")
    nivel = st.multiselect("Mostrar", ["FALHA", "RESSALVA", "OK"], default=["FALHA", "RESSALVA"])
    icone = {"OK": "✅", "RESSALVA": "⚠️", "FALHA": "❌"}
    for g, sub in itens[itens["nivel"].isin(nivel)].groupby("grupo", sort=False):
        st.markdown(f"#### {g}")
        for i in sub.itertuples():
            st.markdown(f"{icone[i.nivel]} **{i.verificacao}** — {i.detalhe}")

tabs = q.get("tabelas", {})
if "reconciliacao_munzona" in tabs:
    st.markdown("#### Reconciliação com os agregados oficiais por município/zona")
    st.dataframe(pd.DataFrame(tabs["reconciliacao_munzona"]), hide_index=True, width="stretch")
if "pareamento" in tabs:
    st.markdown("#### Pareamento entre turnos")
    st.dataframe(pd.DataFrame(tabs["pareamento"]), hide_index=True, width="stretch")
if tabs.get("diagnostico_nao_pareadas"):
    st.markdown("#### Diagnóstico das seções presentes em um só turno")
    st.dataframe(pd.DataFrame(tabs["diagnostico_nao_pareadas"]), hide_index=True, width="stretch")
    nao = P.q("""SELECT CHAVE_SECAO, STATUS_PAREAMENTO, DIAGNOSTICO_PAREAMENTO, APTOS_1, APTOS_2,
                        LULA_1, LULA_2, FLAVIO_1, FLAVIO_2 FROM secoes WHERE STATUS_PAREAMENTO <> 'PAREADA'
                 ORDER BY CHAVE_SECAO""")
    st.dataframe(nao, hide_index=True, width="stretch", height=260)
if "votaveis" in tabs:
    st.markdown("#### Votáveis encontrados nos arquivos e sua classificação")
    st.dataframe(pd.DataFrame(tabs["votaveis"]), hide_index=True, width="stretch")
if tabs.get("validacao_amostra_erros"):
    st.markdown("#### Divergências na validação independente")
    st.dataframe(pd.DataFrame(tabs["validacao_amostra_erros"]), hide_index=True, width="stretch")

st.markdown("#### Fontes lidas")
for f, a in q.get("fontes", {}).items():
    with st.expander(f"{f} — {a['arquivo']}"):
        st.json(a)

c = P.caminhos()
if c.qualidade_md.exists():
    st.download_button("Baixar relatório (Markdown)", c.qualidade_md.read_bytes(), file_name="qualidade.md")
