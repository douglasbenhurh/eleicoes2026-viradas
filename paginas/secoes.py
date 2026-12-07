"""Análise das seções: tabela pesquisável com os dois turnos lado a lado."""

import streamlit as st

import painel as P

P.cabecalho("Análise das seções", "Resultados por seção, 1º e 2º turno lado a lado. Filtre, ordene e exporte.")
P.faixa_modo_e_gate()
P.seletor_escopo("sec")
P.selo("OBSERVADO")

filt, par = P.filtro_sql("s.")
c1, c2, c3, c4 = st.columns(4)
status = c1.multiselect("Pareamento", ["PAREADA", "SO_1T", "SO_2T"], placeholder="Todos")
qual = c2.multiselect("Qualidade da comparação", P.q("SELECT DISTINCT QUALIDADE_COMPARACAO FROM secoes")
                      ["QUALIDADE_COMPARACAO"].tolist(), placeholder="Todas")
inv = c3.multiselect("Liderança", P.q("SELECT DISTINCT INVERSAO FROM secoes WHERE INVERSAO IS NOT NULL")
                     ["INVERSAO"].tolist(), placeholder="Todas")
min_apt = c4.number_input("Aptos mínimos (2º turno)", 0, 5000, 0, step=50)
c5, c6, c7 = st.columns([2, 1.2, 1.2])
busca = c5.text_input("Buscar (chave UF-MUN-ZONA-SEÇÃO, nome do local ou do município)")
so_atip = c6.toggle("Só atípicas")
so_inv = c7.toggle("Só com inversão")

cond, p = [filt], list(par)
if status:
    cond.append(f"s.STATUS_PAREAMENTO IN ({','.join('?' * len(status))})"); p += status
if qual:
    cond.append(f"s.QUALIDADE_COMPARACAO IN ({','.join('?' * len(qual))})"); p += qual
if inv:
    cond.append(f"s.INVERSAO IN ({','.join('?' * len(inv))})"); p += inv
if min_apt:
    cond.append("coalesce(s.APTOS_2, s.APTOS_1) >= ?"); p.append(min_apt)
if busca:
    cond.append("(s.CHAVE_SECAO ILIKE ? OR s.NM_LOCAL_VOTACAO ILIKE ? OR s.NM_MUNICIPIO ILIKE ?)")
    p += [f"%{busca}%"] * 3
if so_atip:
    cond.append("a.ATIPICA")
if so_inv:
    cond.append("s.INVERSAO LIKE '%→%'")
where = " AND ".join(cond)

COLS = """s.CHAVE_SECAO, s.NM_MUNICIPIO, s.NR_ZONA, s.NR_SECAO, s.NM_LOCAL_VOTACAO, s.STATUS_PAREAMENTO,
          s.QUALIDADE_COMPARACAO, s.APTOS_1, s.APTOS_2, s.ABSTENCOES_1, s.ABSTENCOES_2,
          s.LULA_1, s.LULA_2, s.D_LULA, s.FLAVIO_1, s.FLAVIO_2, s.D_FLAVIO, s.OUTROS_1,
          s.BRANCOS_1, s.BRANCOS_2, s.NULOS_1, s.NULOS_2, s.MARGEM_VOTOS_1, s.MARGEM_VOTOS_2, s.D_MARGEM_VOTOS,
          s.PV_LULA_1, s.PV_LULA_2, s.DPV_MARGEM, s.DPA_ABST, s.LIDER_1, s.LIDER_2, s.INVERSAO,
          s.PART_DM_NACIONAL_PCT, a.Z_ROBUSTO, a.ATIPICA"""
ordem = st.selectbox("Ordenar por", ["|Δ margem (votos)| decrescente", "Δ margem (votos) decrescente",
                                     "Δ margem (votos) crescente", "Δ margem p.p. válidos decrescente",
                                     "Chave da seção"])
order_sql = {"|Δ margem (votos)| decrescente": "abs(s.D_MARGEM_VOTOS) DESC NULLS LAST",
             "Δ margem (votos) decrescente": "s.D_MARGEM_VOTOS DESC NULLS LAST",
             "Δ margem (votos) crescente": "s.D_MARGEM_VOTOS ASC NULLS LAST",
             "Δ margem p.p. válidos decrescente": "s.DPV_MARGEM DESC NULLS LAST",
             "Chave da seção": "s.CHAVE_SECAO"}[ordem]
base_sql = f"FROM secoes s LEFT JOIN atip a USING (CHAVE_SECAO) WHERE {where}"
n = P.q(f"SELECT count(*) n {base_sql}", p)["n"].iloc[0]
LIM = 5000
df = P.q(f"SELECT {COLS} {base_sql} ORDER BY {order_sql} LIMIT {LIM}", p)
st.caption(f"{P.br(n)} seções no filtro" + (f" — exibindo as {LIM} primeiras pela ordenação." if n > LIM else "."))

cc = st.column_config
ev = st.dataframe(df, hide_index=True, width="stretch", height=520, on_select="rerun", selection_mode="single-row",
                  column_config={
                      "CHAVE_SECAO": cc.TextColumn("Seção", pinned=True), "NM_MUNICIPIO": "Município",
                      "NR_ZONA": "Zona", "NR_SECAO": "Nº", "NM_LOCAL_VOTACAO": "Local",
                      "D_MARGEM_VOTOS": cc.NumberColumn("Δ margem", format="%+d"),
                      "DPV_MARGEM": cc.NumberColumn("Δ margem p.p. válidos", format="%+.2f"),
                      "PV_LULA_1": cc.NumberColumn("% Lula válidos 1T", format="%.2f"),
                      "PV_LULA_2": cc.NumberColumn("% Lula válidos 2T", format="%.2f"),
                      "DPA_ABST": cc.NumberColumn("Δ abstenção p.p. aptos", format="%+.2f"),
                      "PART_DM_NACIONAL_PCT": cc.NumberColumn("% da Δ margem nacional", format="%+.5f"),
                      "Z_ROBUSTO": cc.NumberColumn("z atípico", format="%+.1f")})
if ev.selection.rows:
    s = df.iloc[ev.selection.rows[0]]
    mun = P.q("SELECT CD_MUNICIPIO, SG_UF FROM secoes WHERE CHAVE_SECAO = ?", [s["CHAVE_SECAO"]]).iloc[0]
    P.ir_para(mun["SG_UF"], int(mun["CD_MUNICIPIO"]), int(s["NR_ZONA"]), s["CHAVE_SECAO"], pagina="paginas/secao.py")

if st.button("Preparar exportação CSV de todo o filtro"):
    tudo = P.q(f"SELECT s.* EXCLUDE (DS_ENDERECO_1, DS_ENDERECO_2), a.Z_ROBUSTO, a.ATIPICA {base_sql} "
               f"ORDER BY s.CHAVE_SECAO", p)
    st.download_button(f"Baixar {P.br(len(tudo))} seções (CSV ; decimal vírgula)",
                       tudo.to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig"),
                       file_name=f"secoes_{P.modo_atual()}.csv", mime="text/csv")
