"""Detalhes da seção: resultados completos dos dois turnos, cálculos e fonte original."""

import re

import numpy as np
import pandas as pd
import streamlit as st

import painel as P

P.cabecalho("Detalhes da seção", "Escolha qualquer seção da base para comparar os dois turnos.")
P.faixa_modo_e_gate()
e = P.escopo()

# ---------- Seleção
P.seletor_escopo("det")
e = P.escopo()
filt, par = P.filtro_sql()
c1, c2 = st.columns([1, 2])
chave_txt = c2.text_input("…ou digite a chave (UF-MUNICÍPIO-ZONA-SEÇÃO, ex.: SP-71072-0001-0123)",
                          value=e["secao"] or "")
if e["zona"] is not None:
    lista = P.q(f"SELECT CHAVE_SECAO FROM secoes WHERE {filt} ORDER BY NR_SECAO", par)["CHAVE_SECAO"].tolist()
    idx = lista.index(e["secao"]) if e["secao"] in lista else 0
    escolhida = c1.selectbox("Seção", lista, index=idx) if lista else None
else:
    escolhida = None
    c1.caption("Escolha estado, município e zona para listar as seções.")
chave = chave_txt.strip().upper() if chave_txt.strip() and chave_txt.strip().upper() != (e["secao"] or "") else escolhida
if not chave:
    st.stop()

s = P.q("SELECT * FROM secoes WHERE CHAVE_SECAO = ?", [chave])
if s.empty:
    st.error(f"Seção {chave} não encontrada na base.")
    st.stop()
s = s.iloc[0]
if chave != e["secao"]:
    st.session_state.update({"nav_uf": s["SG_UF"], "nav_mun": int(s["CD_MUNICIPIO"]),
                             "nav_zona": int(s["NR_ZONA"]), "nav_secao": chave})
    st.rerun()  # atualiza seletores e trilha de navegação

st.subheader(f"Seção {int(s['NR_SECAO'])} · Zona {int(s['NR_ZONA'])} · "
             f"{str(s['NM_MUNICIPIO']).title()} ({s['SG_UF']})")
st.caption(f"Chave {chave} · Local: {s['NM_LOCAL_VOTACAO'] or '—'} · {s['DS_ENDERECO'] or ''}")

# ---------- Navegação de volta
b = st.columns(4)
if b[0].button("← Zona", width="stretch"):
    P.ir_para(s["SG_UF"], int(s["CD_MUNICIPIO"]), int(s["NR_ZONA"]), chave, pagina="paginas/panorama.py")
if b[1].button("← Município", width="stretch"):
    P.ir_para(s["SG_UF"], int(s["CD_MUNICIPIO"]), pagina="paginas/panorama.py")
if b[2].button("← Estado", width="stretch"):
    P.ir_para(s["SG_UF"], pagina="paginas/panorama.py")
if b[3].button("← Brasil", width="stretch"):
    P.ir_para(pagina="paginas/panorama.py")

# ---------- Status
cor = {"Pareada — comparação direta": "🟢"}.get(s["QUALIDADE_COMPARACAO"], "🟡")
st.markdown(f"**Pareamento:** {s['STATUS_PAREAMENTO']} · **Qualidade da comparação:** {cor} "
            f"{s['QUALIDADE_COMPARACAO']}" + (f" · **Diagnóstico:** {s['DIAGNOSTICO_PAREAMENTO']}"
                                              if s["DIAGNOSTICO_PAREAMENTO"] else ""))
flags = [n[2:].replace("_", " ").lower() for n in s.index
         if n.startswith("F_") and pd.notna(s[n]) and bool(s[n])]
if flags:
    st.markdown("**Marcadores:** " + " · ".join(flags))

# ---------- Tabela lado a lado
P.selo("OBSERVADO")
nomes = P.nomes_candidatos()
linhas = [("Eleitores aptos", "APTOS"), ("Comparecimento", "COMPARECIMENTO"), ("Abstenções", "ABSTENCOES"),
          ("Lula", "LULA"), ("Flávio Bolsonaro", "FLAVIO")]
linhas += [(f"{nomes.get(nr, nr)} (nº {nr})", f"C{nr}") for nr in P.eliminados()]
linhas += [("Brancos", "BRANCOS"), ("Nulos", "NULOS"),
           ("Nulos técnicos (candidatura sem validade oficial)", "NULOS_TEC"),
           ("Anulados (apuração em separado)", "ANULADOS")]


def v(col, t):
    x = s.get(f"{col}_{t}")
    return None if x is None or pd.isna(x) else float(x)


tab = []
for rotulo, col in linhas:
    a, b_ = v(col, 1), v(col, 2)
    if re.fullmatch(r"C\d+", col):  # candidato eliminado: não existe no 2º turno
        b_ = 0.0 if a is not None and s["STATUS_PAREAMENTO"] != "SO_1T" else None
    tab.append({"Categoria": rotulo, "1º turno": a, "2º turno": b_,
                "Δ (2º − 1º)": (b_ - a) if a is not None and b_ is not None else None,
                "% aptos 1º": a / v("APTOS", 1) * 100 if a is not None and v("APTOS", 1) else None,
                "% aptos 2º": b_ / v("APTOS", 2) * 100 if b_ is not None and v("APTOS", 2) else None})
tab = pd.DataFrame(tab)
st.dataframe(tab, hide_index=True, width="stretch",
             column_config={k: st.column_config.NumberColumn(k, format="%.2f" if k.startswith("%") else
                                                              ("%+d" if k.startswith("Δ") else "%d"))
                            for k in tab.columns if k != "Categoria"})

# ---------- Cálculos
st.markdown("#### Cálculos")
c = st.columns(3)
c[0].markdown(
    f"- Válidos: {P.br(s['VALIDOS_1'])} → {P.br(s['VALIDOS_2'])}\n"
    f"- Lula nos válidos: {P.pct(s['PV_LULA_1'])} → {P.pct(s['PV_LULA_2'])} "
    f"({P.br(s['DPV_LULA'], 2, True)} p.p.)\n"
    f"- Flávio nos válidos: {P.pct(s['PV_FLAVIO_1'])} → {P.pct(s['PV_FLAVIO_2'])} "
    f"({P.br(s['DPV_FLAVIO'], 2, True)} p.p.)")
c[1].markdown(
    f"- Margem Lula − Flávio: {P.br(s['MARGEM_VOTOS_1'], sinal=True)} → {P.br(s['MARGEM_VOTOS_2'], sinal=True)} votos\n"
    f"- Δ margem: **{P.br(s['D_MARGEM_VOTOS'], sinal=True)} votos** · {P.br(s['DPV_MARGEM'], 2, True)} p.p. válidos · "
    f"{P.br(s['DPA_MARGEM'], 2, True)} p.p. aptos\n"
    f"- Liderança: {s['LIDER_1'] or '—'} → {s['LIDER_2'] or '—'} ({s['INVERSAO'] or 'n/d'})")
c[2].markdown(
    f"- Abstenção: {P.pct(s['PA_ABST_1'])} → {P.pct(s['PA_ABST_2'])} ({P.br(s['DPA_ABST'], 2, True)} p.p. aptos)\n"
    f"- Brancos: {P.pct(s['PC_BRANCOS_1'])} → {P.pct(s['PC_BRANCOS_2'])} do comparecimento\n"
    f"- Nulos: {P.pct(s['PC_NULOS_1'])} → {P.pct(s['PC_NULOS_2'])} do comparecimento")

# Contribuição para a mudança de margem em cada nível
dm_mun = P.agregado("municipio")
dm_mun = dm_mun[(dm_mun["SG_UF"] == s["SG_UF"]) & (dm_mun["CD_MUNICIPIO"] == s["CD_MUNICIPIO"])]["CONTRIB_MARGEM"]
dm_uf = P.agregado("uf").set_index("SG_UF").loc[s["SG_UF"], "CONTRIB_MARGEM"]
dm_br = P.agregado("brasil")["CONTRIB_MARGEM"].iloc[0]
rank = P.q("""SELECT count(*) + 1 AS pos, (SELECT count(*) FROM secoes WHERE SG_UF = ? AND CD_MUNICIPIO = ?) AS n
              FROM secoes WHERE SG_UF = ? AND CD_MUNICIPIO = ? AND CONTRIB_MARGEM > ?""",
           [s["SG_UF"], s["CD_MUNICIPIO"], s["SG_UF"], s["CD_MUNICIPIO"], s["CONTRIB_MARGEM"]]).iloc[0]
st.markdown("#### Contribuição para a mudança da margem")
P.selo("CONTÁBIL")
k = st.columns(4)
k[0].metric("Contribuição da seção", P.br(s["CONTRIB_MARGEM"], sinal=True) + " votos")
k[1].metric("Do município", f"{s['CONTRIB_MARGEM'] / dm_mun.iloc[0] * 100:+.3f}%" if len(dm_mun) and dm_mun.iloc[0] else "—")
k[2].metric("Do estado", f"{s['CONTRIB_MARGEM'] / dm_uf * 100:+.4f}%" if dm_uf else "—")
k[3].metric("Do Brasil", f"{s['CONTRIB_MARGEM'] / dm_br * 100:+.5f}%" if dm_br else "—")
st.caption(f"Posição no município: {int(rank['pos'])}ª de {int(rank['n'])} seções no ganho de margem pró-Lula. "
           "Contribuição = (Lula − Flávio no 2º) − (Lula − Flávio no 1º); turno ausente conta como zero, "
           "de forma que a soma de todas as seções é exatamente a mudança nacional.")

# ---------- Atipicidade
at = P.q("SELECT * FROM atip WHERE CHAVE_SECAO = ?", [chave])
if len(at):
    a = at.iloc[0]
    st.markdown("#### Comparação com o padrão esperado")
    P.selo("ASSOCIAÇÃO")
    st.markdown(f"Δ margem observada {P.br(s['DPV_MARGEM'], 2, True)} p.p. · esperada pelo modelo "
                f"{P.br(a['ESPERADO_DPV_MARGEM'], 2, True)} p.p. · resíduo {P.br(a['RESIDUO'], 2, True)} p.p. · "
                f"z robusto **{P.br(a['Z_ROBUSTO'], 1, True)}**" + (" → **atípica**" if a["ATIPICA"] else ""))
    st.caption(f"Fatores que podem explicar diferenças: {a['FATORES_POSSIVEIS']}. Uma mudança incomum não "
               "indica fraude ou irregularidade; indica apenas que a seção difere do padrão estatístico local.")

# ---------- Fonte
st.markdown("#### Fonte original")
m = P.meta()
fontes = m.get("fontes", {})
txt = []
for t in (1, 2):
    if pd.notna(s.get(f"LINHA_VOTOS_MIN_{t}")):
        txt.append(f"- **{t}º turno — votação:** `{fontes.get('votacao_secao', '?')}` → `{s[f'MEMBRO_VOTOS_{t}']}`, "
                   f"linhas {int(s[f'LINHA_VOTOS_MIN_{t}'])}–{int(s[f'LINHA_VOTOS_MAX_{t}'])} (registros da seção)")
    if pd.notna(s.get(f"LINHA_DETALHE_{t}")):
        txt.append(f"- **{t}º turno — detalhe da apuração:** `{fontes.get('detalhe_secao', '?')}` → "
                   f"`{s[f'MEMBRO_DETALHE_{t}']}`, linha {int(s[f'LINHA_DETALHE_{t}'])}")
st.markdown("\n".join(txt) + f"\n\nConjunto de dados: [{m.get('url_dataset', '')}]({m.get('url_dataset', '')})")
st.caption("Os números de linha referem-se ao CSV dentro do ZIP original (linha 1 = cabeçalho). "
           "No arquivo de votação, a seção ocupa um registro por votável dentro do intervalo indicado.")
if pd.notna(s.get("LAT_LOCAL")) and pd.notna(s.get("LON_LOCAL")):
    st.caption(f"Coordenada do local de votação (cadastro do TSE): {s['LAT_LOCAL']:.5f}, {s['LON_LOCAL']:.5f}")
