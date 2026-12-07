"""
painel.py — Infraestrutura comum das páginas do dashboard.

  * modo de dados (real/demo) e gate de qualidade;
  * conexão DuckDB em cache sobre os Parquets (consultas filtradas, sem
    carregar a base inteira a cada interação);
  * estado de navegação Brasil → UF → Município → Zona → Seção;
  * selos de natureza do resultado (observado / contábil / associação / estimativa);
  * formatação no padrão brasileiro e escalas de cor.
"""

from __future__ import annotations

import json
import os

import duckdb
import numpy as np
import pandas as pd
import streamlit as st

import config as cfg

# ---------------------------------------------------------------------------
# Cores (escalas divergentes com cinza neutro no zero)
# ---------------------------------------------------------------------------
NEUTRO = "#f0efec"
ESCALA_MARGEM = [[0.00, "#0d366b"], [0.25, "#2a78d6"], [0.45, "#9ec5f4"], [0.50, NEUTRO],
                 [0.55, "#f2b8b5"], [0.75, "#e34948"], [1.00, "#8f1d1c"]]          # azul=Flávio, vermelho=Lula
ESCALA_VARIACAO = [[0.00, "#0b5e43"], [0.25, "#1baf7a"], [0.45, "#a6e3cb"], [0.50, NEUTRO],
                   [0.55, "#f7c3a9"], [0.75, "#eb6834"], [1.00, "#9a3a12"]]        # verde=caiu, laranja=subiu
COR_LULA, COR_FLAVIO = "#e34948", "#2a78d6"

SELOS = {
    "OBSERVADO": ("#0b7a55", "Dado observado", "Contagem ou soma direta dos arquivos oficiais do TSE."),
    "CONTÁBIL": ("#1f5fae", "Decomposição contábil", "Identidade aritmética exata entre totais; "
                 "não indica quem votou em quem."),
    "ASSOCIAÇÃO": ("#5b46c9", "Associação estatística", "Correlação/regressão entre territórios; "
                   "não é causalidade nem comportamento individual."),
    "ESTIMATIVA": ("#b4521e", "Estimativa (inferência ecológica)", "Modelo com hipóteses fortes e "
                   "incerteza; nunca é fato individual comprovado."),
}


def selo(tipo: str) -> None:
    cor, titulo, texto = SELOS[tipo]
    st.markdown(f"<div style='border-left:4px solid {cor};padding:4px 10px;margin:4px 0 10px 0;"
                f"background:rgba(127,127,127,.06)'><b style='color:{cor}'>{titulo.upper()}</b>"
                f" — <span style='opacity:.85'>{texto}</span></div>", unsafe_allow_html=True)


def br(n, casas: int = 0, sinal: bool = False) -> str:
    if n is None or (isinstance(n, float) and not np.isfinite(n)) or pd.isna(n):
        return "—"
    s = f"{n:{'+' if sinal else ''},.{casas}f}"
    return s.replace(",", "§").replace(".", ",").replace("§", ".")


def pct(n, casas: int = 2, sinal: bool = False) -> str:
    return "—" if n is None or pd.isna(n) else br(n, casas, sinal) + ("%" if not sinal else " p.p.")


# ---------------------------------------------------------------------------
# Modo e gate
# ---------------------------------------------------------------------------
def modos_disponiveis() -> list[str]:
    return [m for m in cfg.MODOS if cfg.caminhos(m).secoes.exists()]


def modo_atual() -> str:
    disp = modos_disponiveis()
    if not disp:
        st.error("Nenhuma base processada. Rode `python pipeline.py --modo real` "
                 "(ou `--modo demo --gerar-demo` para testar).")
        st.stop()
    padrao = os.environ.get("ELEICOES_MODO", "real")
    if "modo" not in st.session_state or st.session_state["modo"] not in disp:
        st.session_state["modo"] = padrao if padrao in disp else disp[0]
    return st.session_state["modo"]


def caminhos() -> cfg.Caminhos:
    return cfg.caminhos(modo_atual())


@st.cache_data(show_spinner=False)
def _ler_json(caminho: str, _mtime: float) -> dict:
    return json.loads(open(caminho, encoding="utf-8").read())


def qualidade() -> dict:
    c = caminhos()
    if not c.qualidade_json.exists():
        return {"status": "INEXISTENTE", "itens": []}
    return _ler_json(str(c.qualidade_json), c.qualidade_json.stat().st_mtime)


def resumo_analise() -> dict:
    p = caminhos().analise / "resumo.json"
    return _ler_json(str(p), p.stat().st_mtime) if p.exists() else {}


def meta() -> dict:
    p = caminhos().meta_json
    return _ler_json(str(p), p.stat().st_mtime) if p.exists() else {}


def faixa_modo_e_gate(exigir_aprovado: bool = True) -> dict:
    """Mostra a faixa de demonstração e aplica o gate de qualidade."""
    q = qualidade()
    if modo_atual() == "demo":
        st.warning("**DEMONSTRAÇÃO — DADOS SINTÉTICOS.** Números aleatórios gerados por "
                   "`gerar_dados_demo.py` para testar o painel. Não são resultados eleitorais.", icon="🧪")
    if q["status"] == "REPROVADO" and exigir_aprovado:
        st.error("**A base não passou na auditoria de integridade.** Os resultados não são exibidos até "
                 "que as falhas sejam resolvidas. Veja a página *Qualidade dos dados*.")
        for i in q["itens"]:
            if i["nivel"] == "FALHA":
                st.markdown(f"- ❌ **{i['verificacao']}** — {i['detalhe']}")
        st.stop()
    if q["status"] == "INEXISTENTE" and exigir_aprovado:
        st.error("Relatório de qualidade ausente — rode o pipeline completo.")
        st.stop()
    return q


# ---------------------------------------------------------------------------
# Dados (DuckDB sobre Parquet)
# ---------------------------------------------------------------------------
@st.cache_resource(show_spinner=False)
def _conexao(modo: str, _assinatura: tuple) -> duckdb.DuckDBPyConnection:
    c = cfg.caminhos(modo)
    con = duckdb.connect()
    # Arquivos temporários (se houver) ficam junto aos dados do modo, não na pasta do código
    con.execute(f"SET temp_directory = '{(c.staging / 'tmp_painel').as_posix()}'")
    con.execute(f"CREATE VIEW secoes AS SELECT * FROM read_parquet('{c.secoes.as_posix()}')")
    for nome, arq in (("ind", "indicadores_secao"), ("atip", "q10_atipicas")):
        p = c.analise / f"{arq}.parquet"
        if p.exists():
            con.execute(f"CREATE VIEW {nome} AS SELECT * FROM read_parquet('{p.as_posix()}')")
        else:
            con.execute(f"CREATE VIEW {nome} AS SELECT NULL::VARCHAR AS CHAVE_SECAO WHERE false")
    return con


def con() -> duckdb.DuckDBPyConnection:
    c = caminhos()
    assinatura = tuple(p.stat().st_mtime for p in [c.secoes] + sorted(c.analise.glob("*.parquet")))
    return _conexao(c.modo, assinatura)


def q(sql: str, params: list | None = None) -> pd.DataFrame:
    """Consulta parametrizada (converte escalares numpy para tipos Python).

    A conexão em cache é compartilhada por todas as sessões (threads). O DuckDB 2.x recusa
    duas chamadas simultâneas na mesma conexão, então cada consulta usa um cursor próprio
    (mesmo banco em memória, mesmas views)."""
    params = [p.item() if hasattr(p, "item") else p for p in (params or [])]
    cur = con().cursor()
    try:
        return cur.execute(sql, params).df()
    finally:
        cur.close()


@st.cache_data(show_spinner=False)
def _agregado(modo: str, nivel: str, _mtime: float) -> pd.DataFrame:
    return pd.read_parquet(cfg.caminhos(modo).agregado(nivel))


def agregado(nivel: str) -> pd.DataFrame:
    c = caminhos()
    return _agregado(c.modo, nivel, c.agregado(nivel).stat().st_mtime)


@st.cache_data(show_spinner=False)
def _analise(modo: str, nome: str, _mtime: float) -> pd.DataFrame:
    return pd.read_parquet(cfg.caminhos(modo).analise / f"{nome}.parquet")


def analise(nome: str) -> pd.DataFrame:
    p = caminhos().analise / f"{nome}.parquet"
    return _analise(caminhos().modo, nome, p.stat().st_mtime) if p.exists() else pd.DataFrame()


@st.cache_resource(show_spinner=False)
def geojson() -> dict | None:
    return json.loads(cfg.GEOJSON_FILE.read_text(encoding="utf-8")) if cfg.GEOJSON_FILE.exists() else None


def nomes_candidatos() -> dict:
    cand = pd.read_parquet(caminhos().candidatos)
    return dict(zip(cand["NR_VOTAVEL"].astype(int), cand["NM_VOTAVEL"]))


def eliminados() -> list[int]:
    return [int(x) for x in meta().get("eliminados", [])]


# ---------------------------------------------------------------------------
# Navegação Brasil → UF → Município → Zona → Seção
# ---------------------------------------------------------------------------
NIVEIS_NAV = ["uf", "mun", "zona", "secao"]


def escopo() -> dict:
    return {k: st.session_state.get(f"nav_{k}") for k in NIVEIS_NAV}


def ir_para(uf=None, mun=None, zona=None, secao=None, pagina: str | None = None) -> None:
    for k, v in zip(NIVEIS_NAV, (uf, mun, zona, secao)):
        st.session_state[f"nav_{k}"] = v
    if pagina:
        st.switch_page(pagina)
    else:
        st.rerun()


def nome_municipio(uf: str, mun: int) -> str:
    a = agregado("municipio")
    r = a[(a["SG_UF"] == uf) & (a["CD_MUNICIPIO"] == mun)]
    return str(r["NM_MUNICIPIO"].iloc[0]).title() if len(r) else str(mun)


def nivel_atual() -> tuple[str, list[str], list]:
    """(nível, colunas-chave, valores) do escopo corrente."""
    e = escopo()
    if e["zona"] is not None:
        return "zona", ["SG_UF", "CD_MUNICIPIO", "NR_ZONA"], [e["uf"], e["mun"], e["zona"]]
    if e["mun"] is not None:
        return "municipio", ["SG_UF", "CD_MUNICIPIO"], [e["uf"], e["mun"]]
    if e["uf"] is not None:
        return "uf", ["SG_UF"], [e["uf"]]
    return "brasil", [], []


def filtro_sql(prefixo: str = "") -> tuple[str, list]:
    _, cols, vals = nivel_atual()
    if not cols:
        return "TRUE", []
    return " AND ".join(f"{prefixo}{c} = ?" for c in cols), vals


def migalhas() -> None:
    """Trilha de navegação na barra lateral, com botões para subir de nível."""
    e = escopo()
    st.sidebar.markdown("**Escopo atual**")
    if st.sidebar.button("🇧🇷 Brasil", width="stretch", key="nav_btn_br"):
        ir_para()
    if e["uf"]:
        if st.sidebar.button(f"↳ {e['uf']}", width="stretch", key="nav_btn_uf"):
            ir_para(e["uf"])
    if e["mun"] is not None:
        if st.sidebar.button(f"↳↳ {nome_municipio(e['uf'], e['mun'])}", width="stretch",
                             key="nav_btn_mun"):
            ir_para(e["uf"], e["mun"])
    if e["zona"] is not None:
        if st.sidebar.button(f"↳↳↳ Zona {e['zona']}", width="stretch", key="nav_btn_zona"):
            ir_para(e["uf"], e["mun"], e["zona"])
    if e["secao"]:
        st.sidebar.caption(f"Seção selecionada: **{e['secao']}**")


def _ao_mudar_escopo(chave: str, nivel: str) -> None:
    """Callback: o usuário mudou um dos seletores; desce até o nível escolhido."""
    uf = st.session_state.get(f"{chave}_uf")
    uf = None if uf == "Brasil" else uf
    mun = st.session_state.get(f"{chave}_mun") if uf and nivel != "uf" else None
    zona = st.session_state.get(f"{chave}_zona") if mun is not None and nivel == "zona" else None
    for k, v in zip(NIVEIS_NAV, (uf, mun, zona, None)):
        st.session_state[f"nav_{k}"] = v


def seletor_escopo(chave: str = "sel") -> None:
    """Selectboxes encadeados para descer de nível em qualquer página.

    O escopo (nav_*) é a fonte da verdade. Com `key`, o selectbox guarda o próprio valor entre
    reruns e ignora `index` (Streamlit >= 1.5x); por isso o valor de cada widget é alinhado ao
    escopo antes de desenhá-lo, e a escolha do usuário volta ao escopo pelo callback. Sem isso,
    um `ir_para` (clique em tabela/mapa, página da seção) era desfeito no rerun seguinte."""
    e = escopo()
    a_mun = agregado("municipio")
    c1, c2, c3 = st.columns(3)
    ufs = ["Brasil"] + sorted(agregado("uf")["SG_UF"].tolist())
    st.session_state[f"{chave}_uf"] = e["uf"] if e["uf"] in ufs else "Brasil"
    uf = c1.selectbox("Estado", ufs, key=f"{chave}_uf", on_change=_ao_mudar_escopo, args=(chave, "uf"))
    uf = None if uf == "Brasil" else uf
    mun = zona = None
    if uf:
        m = a_mun[a_mun["SG_UF"] == uf].sort_values("NM_MUNICIPIO")
        opcoes = [None] + m["CD_MUNICIPIO"].tolist()
        rot = dict(zip(m["CD_MUNICIPIO"], m["NM_MUNICIPIO"].astype(str).str.title()))
        st.session_state[f"{chave}_mun"] = e["mun"] if e["mun"] in opcoes else None
        mun = c2.selectbox("Município", opcoes, format_func=lambda x: "Todos" if x is None else rot[x],
                           key=f"{chave}_mun", on_change=_ao_mudar_escopo, args=(chave, "mun"))
    if mun is not None:
        z = agregado("zona")
        zonas = [None] + sorted(z[(z["SG_UF"] == uf) & (z["CD_MUNICIPIO"] == mun)]["NR_ZONA"].astype(int).tolist())
        st.session_state[f"{chave}_zona"] = e["zona"] if e["zona"] in zonas else None
        zona = c3.selectbox("Zona", zonas, format_func=lambda x: "Todas" if x is None else f"Zona {x}",
                            key=f"{chave}_zona", on_change=_ao_mudar_escopo, args=(chave, "zona"))
    if (uf, mun, zona) != (e["uf"], e["mun"], e["zona"]):  # escopo inexistente nas opções
        ir_para(uf, mun, zona)


def cabecalho(titulo: str, subtitulo: str | None = None) -> None:
    st.title(titulo)
    if subtitulo:
        st.caption(subtitulo)


def limite_simetrico(s: pd.Series, q: float = .98) -> float:
    v = s.abs().quantile(q)
    return float(v) if v and np.isfinite(v) else 1.0
