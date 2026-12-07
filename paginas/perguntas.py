"""Respostas quantitativas às perguntas 1–10 no escopo atual."""

import pandas as pd
import streamlit as st

import painel as P

P.cabecalho("Perguntas 1–10", "Respostas quantitativas no escopo selecionado (Brasil, estado, município ou zona).")
P.faixa_modo_e_gate()
P.seletor_escopo("prg")
nivel, cols, vals = P.nivel_atual()
t = P.analise(f"perguntas_{nivel}")
if t.empty:
    st.info("Análises indisponíveis — rode o pipeline completo.")
    st.stop()
for c_, v_ in zip(cols, vals):
    t = t[t[c_] == v_]
r = t.iloc[0]
a = P.agregado(nivel)
for c_, v_ in zip(cols, vals):
    a = a[a[c_] == v_]
ag = a.iloc[0]
B, n = P.br, r["N_PAREADAS"]
pct = lambda x: f"{x / n * 100:.1f}%".replace(".", ",") if n else "—"

P.selo("OBSERVADO")
st.caption(f"Contagens sobre as {B(n)} seções presentes nos dois turnos neste escopo "
           f"(de {B(ag['N_SECOES'])} seções na base). Saldos em votos.")

st.markdown(f"""
**1. Lula aumentou ou reduziu sua votação em quantas seções?**
Aumentou em **{B(r['Q1_LULA_CRESCEU'])}** ({pct(r['Q1_LULA_CRESCEU'])}), saldo de {B(r['Q1_SALDO_LULA_ONDE_CRESCEU'], sinal=True)};
reduziu em **{B(r['Q1_LULA_CAIU'])}** ({pct(r['Q1_LULA_CAIU'])}), saldo de {B(r['Q1_SALDO_LULA_ONDE_CAIU'], sinal=True)}.

**2. E Flávio Bolsonaro?**
Aumentou em **{B(r['Q2_FLAVIO_CRESCEU'])}** ({pct(r['Q2_FLAVIO_CRESCEU'])}), saldo de {B(r['Q2_SALDO_FLAVIO_ONDE_CRESCEU'], sinal=True)};
reduziu em **{B(r['Q2_FLAVIO_CAIU'])}** ({pct(r['Q2_FLAVIO_CAIU'])}), saldo de {B(r['Q2_SALDO_FLAVIO_ONDE_CAIU'], sinal=True)}.

**3. Onde Lula superou Flávio no crescimento?**
Em votos absolutos: **{B(r['Q3_LULA_SUPEROU_ABS'])}** seções ({pct(r['Q3_LULA_SUPEROU_ABS'])}).
Em crescimento proporcional à própria votação do 1º turno: **{B(r['Q3_LULA_SUPEROU_PROP'])}** ({pct(r['Q3_LULA_SUPEROU_PROP'])}).
Em pontos percentuais dos aptos: **{B(r['Q3_LULA_SUPEROU_PP_APTOS'])}** ({pct(r['Q3_LULA_SUPEROU_PP_APTOS'])}).

**4. Inversões de liderança**
**{B(r['Q4_INVERSAO'])}** seções mudaram de líder: {B(r['Q4_INV_PRO_LULA'])} passaram a Lula, {B(r['Q4_INV_PRO_FLAVIO'])} a Flávio
(ambos incluindo saídas de empate) e {B(r['Q4_INVERSAO'] - r['Q4_INV_PRO_LULA'] - r['Q4_INV_PRO_FLAVIO'])} terminaram empatadas. Peso: {B(r['Q4_APTOS_SECOES_INVERTIDAS'])} aptos e
{P.pct(r['Q4_PESO_COMPARECIMENTO_PCT'])} do comparecimento do 2º turno; somam {B(r['Q4_CONTRIB_MARGEM_INVERTIDAS'], sinal=True)} votos na margem.

**5. Abstenção**
Subiu em **{B(r['Q5_ABST_SUBIU'])}** seções (+{B(r['Q5_D_ABST_ONDE_SUBIU'])} abstenções) e caiu em **{B(r['Q5_ABST_CAIU'])}**
({B(r['Q5_D_ABST_ONDE_CAIU'], sinal=True)}). A relação com o desempenho está na página *Origem potencial* (aba B).

**6. Brancos e nulos, separadamente**
Brancos subiram em **{B(r['Q6_BRANCOS_SUBIU'])}** e caíram em **{B(r['Q6_BRANCOS_CAIU'])}** seções (saldo {B(r['Q6_D_BRANCOS_PAREADAS'], sinal=True)});
nulos subiram em **{B(r['Q6_NULOS_SUBIU'])}** e caíram em **{B(r['Q6_NULOS_CAIU'])}** (saldo {B(r['Q6_D_NULOS_PAREADAS'], sinal=True)}).
""")

st.markdown("**7. Locais onde os eliminados foram fortes** — ver tabela e gráfico em *Origem potencial*, aba B.")
q7 = P.analise("q7_eliminados")
if len(q7):
    esc7 = P.escopo()["uf"] if P.escopo()["uf"] in set(q7["ESCOPO"]) else "Brasil"
    st.dataframe(q7[(q7["ELIMINADO"] == "Todos os eliminados") & (q7["ESCOPO"] == esc7)], hide_index=True,
                 width="stretch")
    st.caption(f"Recorte: {esc7} (seções estáveis; quintis nacionais). Razões = Δ do finalista ÷ votos dos eliminados no 1º turno "
               "do mesmo quintil; é uma associação territorial, não transferência individual.")

st.markdown("**8. Quem mais contribuiu para a mudança da margem nacional?**")
q8 = P.resumo_analise().get("q8_concentracao", {})
if q8:
    m = q8["municipio"]
    st.markdown(f"Municípios com saldo pró-Lula: {B(m['n_pro_lula'])} (soma {B(m['bruto_pro_lula'], sinal=True)}); "
                f"pró-Flávio: {B(m['n_pro_flavio'])} (soma {B(m['bruto_pro_flavio'], sinal=True)}). "
                f"Metade do ganho bruto pró-Lula veio de {B(m['n_para_50pct_do_bruto_pro_lula'])} municípios; "
                f"metade do ganho bruto pró-Flávio, de {B(m['n_para_50pct_do_bruto_pro_flavio'])}.")
proximo = {"brasil": "municipio", "uf": "municipio", "municipio": "zona", "zona": "zona"}[nivel]
f = P.agregado(proximo)
for c_, v_ in zip(cols, vals):
    if c_ in f:
        f = f[f[c_] == v_]
rot = "NM_MUNICIPIO" if proximo == "municipio" else "NR_ZONA"
c1, c2 = st.columns(2)
c1.markdown(f"Maiores contribuições pró-Lula ({'municípios' if proximo == 'municipio' else 'zonas'})")
c1.dataframe(f.nlargest(10, "CONTRIB_MARGEM")[["SG_UF", rot, "CONTRIB_MARGEM", "PART_DM_NACIONAL_PCT"]],
             hide_index=True, width="stretch")
c2.markdown("Maiores contribuições pró-Flávio")
c2.dataframe(f.nsmallest(10, "CONTRIB_MARGEM")[["SG_UF", rot, "CONTRIB_MARGEM", "PART_DM_NACIONAL_PCT"]],
             hide_index=True, width="stretch")
st.caption("Seções: página *Viradas e margem*, unidade 'Seção'.")

st.markdown("**9. Cresceu em votos, mas perdeu participação?** (depende do denominador)")
q9 = pd.DataFrame({
    "Denominador": ["% dos aptos", "% do comparecimento", "% dos válidos"],
    "Lula: seções": [r[f"Q9_LULA_CRESCEU_E_PERDEU_{d}"] for d in ("PA", "PC", "PV")],
    "Flávio: seções": [r[f"Q9_FLAVIO_CRESCEU_E_PERDEU_{d}"] for d in ("PA", "PC", "PV")]})
st.dataframe(q9, hide_index=True)
st.caption("Nos válidos, a participação dos finalistas sobe quase sempre no 2º turno porque os eliminados "
           "saem da disputa; o caso 'cresceu e perdeu' é mais informativo nos aptos e no comparecimento, onde "
           "ocorre quando o eleitorado ou o comparecimento crescem mais que os votos do candidato.")

st.markdown("**10. Mudanças estatisticamente atípicas** — ver página *Padrões atípicos*.")
q10 = P.resumo_analise().get("q10", {})
if q10:
    st.markdown(f"Nacionalmente: {B(q10['n_atipicas'])} de {B(q10['n_avaliadas'])} seções avaliadas com |z| > "
                f"{q10['limiar_z']:g}.")
