"""
app.py — ETAPA 5: DASHBOARD (Streamlit, multipágina)

    streamlit run app.py

Navegação analítica: Brasil → Estado → Município → Zona → Seção. O escopo
escolhido em qualquer página vale para todas (barra lateral).

Modo de dados: o painel abre a base REAL quando ela existe; a base de
demonstração só aparece quando selecionada, sempre com faixa de aviso.
Variável de ambiente opcional: ELEICOES_MODO=demo.
"""

import streamlit as st

import painel as P

st.set_page_config(page_title="Eleições 2026 · 1º x 2º turno por seção", page_icon="🗳️", layout="wide")

paginas = {
    "Visão geral": [
        st.Page("paginas/panorama.py", title="Panorama", icon="📊", default=True),
        st.Page("paginas/mapa.py", title="Mapa territorial", icon="🗺️"),
        st.Page("paginas/perguntas.py", title="Perguntas 1–10", icon="❓"),
    ],
    "Investigação": [
        st.Page("paginas/secoes.py", title="Análise das seções", icon="🧾"),
        st.Page("paginas/viradas.py", title="Viradas e margem", icon="🔀"),
        st.Page("paginas/origem.py", title="Origem potencial dos votos", icon="🧭"),
        st.Page("paginas/atipicos.py", title="Padrões atípicos", icon="📈"),
        st.Page("paginas/secao.py", title="Detalhes da seção", icon="🔎"),
    ],
    "Auditoria": [
        st.Page("paginas/qualidade.py", title="Qualidade dos dados", icon="✅"),
    ],
}
pg = st.navigation(paginas)

# ---- Sem base local (ex.: deploy público): baixa o pacote da base real publicado no GitHub
if not P.modos_disponiveis():
    import dados_publicos
    with st.spinner("Baixando a base pública processada (~200 MB, só na primeira vez)..."):
        try:
            dados_publicos.garantir_base()
        except Exception as exc:  # noqa: BLE001 — o erro aparece na página, sem base parcial
            st.error(f"Não foi possível baixar a base pública: {exc}")

# ---- Barra lateral: modo, status da auditoria e escopo
disp = P.modos_disponiveis()
if disp:
    modo = P.modo_atual()
    rotulo = {"real": "Dados reais (TSE)", "demo": "Demonstração (sintético)"}
    escolha = st.sidebar.radio("Base de dados", disp, index=disp.index(modo), format_func=rotulo.get)
    if escolha != modo:
        st.session_state["modo"] = escolha
        for k in P.NIVEIS_NAV:
            st.session_state.pop(f"nav_{k}", None)
        st.rerun()
    q = P.qualidade()
    cor = {"APROVADO": "🟢", "APROVADO COM RESSALVAS": "🟡", "REPROVADO": "🔴"}.get(q["status"], "⚪")
    st.sidebar.markdown(f"**Auditoria:** {cor} {q['status']}")
    m = P.meta()
    if m:
        st.sidebar.caption(f"Processado em {m.get('processado_em', '?')}")
    st.sidebar.divider()
    P.migalhas()

pg.run()
