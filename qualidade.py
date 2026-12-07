"""
qualidade.py — Auditoria de integridade e RELATÓRIO DE QUALIDADE (gate).

Nada é exibido como resultado real se este relatório não estiver APROVADO
(ou APROVADO COM RESSALVAS, com as ressalvas visíveis no painel).

Verificações:
  1. Esquema real de cada arquivo (colunas, falhas de conversão, negativos).
  2. Presença dos dois turnos em todas as fontes obrigatórias.
  3. Identidade dos finalistas conferida pelo nome no arquivo; categorias
     especiais desconhecidas; candidato não finalista no 2º turno.
  4. Duplicatas exatas (removidas e contadas) e chaves conflitantes.
  5. Consistência interna por seção: votos x comparecimento, aptos − comparec.
     x abstenção, brancos/nulos/anulados do arquivo de votação x detalhe.
  6. Pareamento entre turnos: status, diagnóstico, variação de aptos e TTE.
  7. Reconciliação com os agregados OFICIAIS por município/zona (munzona).
  8. Observação do TSE sobre os 39 registros duplicados (TTE).
  9. Validação INDEPENDENTE de uma amostra de seções: relê os ZIPs originais
     com o módulo csv da biblioteca padrão (sem pandas/DuckDB) e compara.
"""

from __future__ import annotations

import csv
import io
import json
import re
import logging
import zipfile
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

import config as cfg
import extract
from transform import deduplicar

log = logging.getLogger(__name__)

APROVADO, RESSALVAS, REPROVADO = "APROVADO", "APROVADO COM RESSALVAS", "REPROVADO"


class Relatorio:
    def __init__(self):
        self.itens: list[dict] = []
        self.tabelas: dict[str, list] = {}

    def add(self, grupo: str, verificacao: str, nivel: str, detalhe: str, valor=None):
        """nivel: OK | RESSALVA | FALHA"""
        self.itens.append(dict(grupo=grupo, verificacao=verificacao, nivel=nivel,
                               detalhe=detalhe, valor=valor))
        (log.error if nivel == "FALHA" else log.warning if nivel == "RESSALVA" else log.info)(
            "[%s] %s — %s", nivel, verificacao, detalhe)

    @property
    def status(self) -> str:
        niveis = {i["nivel"] for i in self.itens}
        return REPROVADO if "FALHA" in niveis else RESSALVAS if "RESSALVA" in niveis else APROVADO


def _br(n) -> str:
    try:
        return f"{int(n):,}".replace(",", ".")
    except (TypeError, ValueError):
        return str(n)


# ===========================================================================
# Verificações
# ===========================================================================
def verificar_esquema(rel: Relatorio, auditorias: dict, modo: str) -> None:
    for fonte, aud in auditorias.items():
        obrig = cfg.FONTES[fonte]["obrigatoria"]
        turnos = {int(t) for t in aud["turnos"]}   # chaves viram texto ao passar por JSON
        if obrig and not {1, 2} <= turnos:
            rel.add("Cobertura", f"Turnos em {fonte}", "FALHA",
                    f"Turnos encontrados: {sorted(turnos)}. O arquivo ainda não contém os dois turnos.")
        else:
            rel.add("Cobertura", f"Turnos em {fonte}", "OK",
                    f"Turnos {sorted(turnos)} — linhas por turno: { {k: _br(v) for k, v in aud['turnos'].items()} }")
        if aud["falhas_numericas"]:
            chave = {"NR_TURNO", "CD_MUNICIPIO", "NR_ZONA", "NR_SECAO", "NR_VOTAVEL", "QT_VOTOS", "QT_APTOS",
                     "QT_COMPARECIMENTO", "QT_ABSTENCOES", "NR_CANDIDATO"}
            grave = {k: v for k, v in aud["falhas_numericas"].items() if k in chave or k.startswith("QT_")}
            rel.add("Esquema", f"Valores vazios ou não numéricos em {fonte}",
                    "FALHA" if grave and obrig else "RESSALVA",
                    f"Contagem por coluna: {aud['falhas_numericas']} — exemplos {aud['exemplos_falhas']}")
        if aud["valores_negativos"]:
            criticos = {"QT_VOTOS", "QT_APTOS", "QT_COMPARECIMENTO", "QT_ABSTENCOES",
                        "QT_VOTOS_NOMINAIS_VALIDOS", "QT_VOTOS_NOMINAIS"}
            grave = obrig and bool(criticos & set(aud["valores_negativos"]))
            rel.add("Esquema", f"Quantidades negativas em {fonte}", "FALHA" if grave else "RESSALVA",
                    f"Colunas QT_ com valores negativos (códigos especiais do TSE?): {aud['valores_negativos']}. "
                    + ("Entrariam nas somas — base reprovada." if grave else ""))
        if len(aud["membros_lidos"]) < len(aud["membros_todos"]):
            rel.add("Esquema", f"Membros do ZIP em {fonte}", "OK",
                    f"Lido(s) só o(s) consolidado(s) {aud['membros_lidos']} — os {len(aud['membros_todos'])} "
                    f"CSVs por UF foram ignorados para não contar em dobro.")
        demo_arquivo = aud["demo"] or cfg.MARCADOR_DEMO in aud["arquivo"].upper()
        if modo == "real" and demo_arquivo:
            rel.add("Separação demo/real", f"Arquivo de demonstração em modo real ({fonte})", "FALHA",
                    "O arquivo tem o marcador DEMO. Dados sintéticos não podem entrar na base real.")
        if modo == "demo" and not demo_arquivo and fonte in ("votacao_secao", "detalhe_secao"):
            rel.add("Separação demo/real", f"Arquivo real em modo demo ({fonte})", "FALHA",
                    "Modo demo só aceita arquivos gerados por gerar_dados_demo.py.")


def verificar_votaveis(rel: Relatorio, con) -> None:
    v = con.execute("SELECT * FROM votaveis").df()
    rel.tabelas["votaveis"] = v.to_dict("records")
    for nr, nome in ((cfg.NR_LULA, "Lula"), (cfg.NR_FLAVIO, "Flávio Bolsonaro")):
        linhas = v[v["NR_VOTAVEL"] == nr]
        if linhas.empty:
            rel.add("Classificação", f"Número {nr} ({nome})", "FALHA", "Não encontrado no arquivo de votação.")
        elif not linhas["NOME_CONFERE"].all():
            rel.add("Classificação", f"Número {nr} ({nome})", "FALHA",
                    f"Nome no arquivo não confere: {linhas['NM_VOTAVEL'].unique().tolist()}")
        else:
            rel.add("Classificação", f"Número {nr} ({nome})", "OK",
                    f"Nome no arquivo: {linhas['NM_VOTAVEL'].iloc[0]} — turnos {sorted(linhas['NR_TURNO'].tolist())}")
    desc = v[v["CATEGORIA"] == "ESPECIAL_DESCONHECIDO"]
    rel.add("Classificação", "Categorias especiais", "RESSALVA" if len(desc) else "OK",
            "Códigos especiais encontrados: " + "; ".join(
                f"{r.NR_VOTAVEL}={r.NM_VOTAVEL} → {r.CATEGORIA}" for r in
                v[v["NR_VOTAVEL"] >= cfg.NR_MIN_ESPECIAL].drop_duplicates("NR_VOTAVEL").itertuples()))
    tec = v[v["CATEGORIA"] == "NULO_TECNICO"]
    rel.add("Classificação", "Candidaturas sem validade oficial (nulos técnicos)", "OK",
            ("Votos nominais destes números constam nos arquivos por seção, mas o arquivo oficial "
             "munzona não lhes atribui votos válidos; são tratados como NULOS TÉCNICOS (fora dos válidos): "
             + "; ".join(f"{r.NR_TURNO}º turno nº {r.NR_VOTAVEL} ({r.NM_VOTAVEL}): {_br(r.VOTOS)} votos"
                         for r in tec.itertuples())) if len(tec)
            else "Nenhuma: todo candidato com votos por seção tem votos válidos no arquivo oficial.",
            int(tec["VOTOS"].sum()) if len(tec) else 0)
    multi = v[v["N_NOMES"] > 1]
    if len(multi):
        rel.add("Classificação", "Número com mais de um nome", "RESSALVA",
                multi[["NR_TURNO", "NR_VOTAVEL", "NM_VOTAVEL"]].to_string(index=False))
    t2 = v[(v["NR_TURNO"] == 2) & (v["CATEGORIA"] == "CANDIDATO")]
    rel.add("Classificação", "Candidatos no 2º turno", "FALHA" if len(t2) else "OK",
            f"Não finalistas com votos no 2º turno: {t2['NM_VOTAVEL'].tolist()}" if len(t2)
            else "Somente os dois finalistas e votos especiais no 2º turno.")


def verificar_duplicidades(rel: Relatorio, info_base: dict, con) -> None:
    for fonte, d in info_base["dedup"].items():
        nivel = "RESSALVA" if d["duplicatas_exatas_removidas"] else "OK"
        rel.add("Duplicidade", f"Duplicatas exatas em {fonte}", nivel,
                f"{_br(d['duplicatas_exatas_removidas'])} linha(s) idêntica(s) removida(s) de "
                f"{_br(d['linhas_brutas'])}. Exemplos: {d['exemplos'][:3]}", d["duplicatas_exatas_removidas"])
    q = con.execute("""SELECT count(*) FILTER (WHERE F_DETALHE_CONFLITANTE) det,
                              count(*) FILTER (WHERE F_VOTAVEL_REPETIDO) vot FROM secoes""").fetchone()
    rel.add("Duplicidade", "Chaves repetidas com valores diferentes", "FALHA" if q[0] else "RESSALVA" if q[1] else "OK",
            f"Seções com mais de uma linha de detalhe (cargo Presidente) com valores diferentes: {q[0]}; "
            f"seções com o mesmo votável repetido: {q[1]}.")


def verificar_consistencia_interna(rel: Relatorio, con) -> None:
    cols = {r[0] for r in con.execute("DESCRIBE secoes").fetchall()}
    n_sec = con.execute("SELECT count(*) FROM secoes").fetchone()[0]
    checks = [("Votos totais = comparecimento", "VOTOS_TOTAL", "COMPARECIMENTO"),
              ("Brancos (votável) = QT_VOTOS_BRANCOS (detalhe)", "BRANCOS", "DET_VOTOS_BRANCOS"),
              ("Nulos (votável) = QT_VOTOS_NULOS (detalhe)", "NULOS", "DET_VOTOS_NULOS"),
              ("Nulos (votável) = QT_TOTAL_VOTOS_NULOS (detalhe)", "NULOS", "DET_TOTAL_VOTOS_NULOS"),
              ("Anulados (votável) = QT_VOTOS_ANULADOS_APU_SEP (detalhe)", "ANULADOS", "DET_VOTOS_ANULADOS_APU_SEP"),
              ("Votos nominais (candidatos + nulos técnicos) = QT_VOTOS_NOMINAIS (detalhe)",
               "(LULA + FLAVIO + OUTROS + coalesce(NULOS_TEC, 0))", "DET_VOTOS_NOMINAIS")]
    resultados = []
    for nome, a, b in checks:
        if f"{b}_1" not in cols:
            rel.add("Consistência interna", nome, "OK", f"Coluna {b[4:] if b.startswith('DET_') else b} "
                    "não existe no detalhe — verificação não aplicável.")
            continue
        a1, a2 = (a.replace("LULA", "LULA_1").replace("FLAVIO", "FLAVIO_1").replace("OUTROS", "OUTROS_1")
                  .replace("NULOS_TEC", "NULOS_TEC_1"), a.replace("LULA", "LULA_2").replace("FLAVIO", "FLAVIO_2")
                  .replace("OUTROS", "coalesce(OUTROS_2, 0)").replace("NULOS_TEC", "NULOS_TEC_2")) \
            if a.startswith("(") else (f"{a}_1", f"{a}_2")
        r = con.execute(f"""SELECT count(*) FILTER (WHERE {a1} <> {b}_1 OR {a2} <> {b}_2),
                                   coalesce(sum(abs({a1} - {b}_1)), 0) + coalesce(sum(abs({a2} - {b}_2)), 0)
                            FROM secoes""").fetchone()
        resultados.append((nome, r[0], r[1]))
    # Para nulos, basta UMA das definições bater (o layout define qual é a equivalente)
    nulos = [x for x in resultados if x[0].startswith("Nulos")]
    melhor_nulo = min(nulos, key=lambda x: x[1]) if nulos else None
    for nome, n_div, soma in resultados:
        if nome.startswith("Nulos") and melhor_nulo and nome != melhor_nulo[0]:
            rel.add("Consistência interna", nome, "OK",
                    f"{_br(n_div)} seções diferem — não é a coluna equivalente (a equivalente é: {melhor_nulo[0]}).")
            continue
        frac = n_div / max(n_sec, 1)
        nivel = "OK" if n_div == 0 else "RESSALVA" if frac <= cfg.TOL_FRACAO_SECOES_INCONSISTENTES else "FALHA"
        rel.add("Consistência interna", nome, nivel,
                f"{_br(n_div)} seção(ões) divergente(s) ({frac:.4%}); soma das diferenças absolutas: {_br(soma)}.",
                n_div)
    # Seção não instalada: aptos > 0, comparecimento 0 e abstenção 0 (o TSE não conta abstenção
    # onde a urna não funcionou). Conferida contra QT_SECOES_NAO_INSTALADAS do munzona.
    r = con.execute("""SELECT count(*) FILTER (WHERE F_ABSTENCAO_INCONSISTENTE),
                              count(*) FILTER (WHERE F_SEM_DETALHE), count(*) FILTER (WHERE F_SEM_VOTOS),
                              count(*) FILTER (WHERE F_ABSTENCAO_INCONSISTENTE AND (
                                  (APTOS_1 > 0 AND COMPARECIMENTO_1 = 0 AND ABSTENCOES_1 = 0)
                                  OR (APTOS_2 > 0 AND COMPARECIMENTO_2 = 0 AND ABSTENCOES_2 = 0))),
                              count(*) FILTER (WHERE APTOS_1 > 0 AND COMPARECIMENTO_1 = 0 AND ABSTENCOES_1 = 0),
                              sum(APTOS_1) FILTER (WHERE APTOS_1 > 0 AND COMPARECIMENTO_1 = 0 AND ABSTENCOES_1 = 0),
                              -- detalhe sem votos COM gente votando = lacuna real; sem comparecimento
                              -- não há o que apurar (seção não instalada ou ninguém votou)
                              count(*) FILTER (WHERE (coalesce(TEM_DETALHE_1, false) AND NOT coalesce(TEM_VOTOS_1, false)
                                                      AND coalesce(COMPARECIMENTO_1, 0) > 0)
                                                  OR (coalesce(TEM_DETALHE_2, false) AND NOT coalesce(TEM_VOTOS_2, false)
                                                      AND coalesce(COMPARECIMENTO_2, 0) > 0))
                       FROM secoes""").fetchone()
    of = None
    if "stg_detalhe_munzona" in {x[0] for x in con.execute(
            "SELECT table_name FROM information_schema.tables").fetchall()}:
        cz = {x[0] for x in con.execute("DESCRIBE stg_detalhe_munzona").fetchall()}
        if {"QT_SECOES_NAO_INSTALADAS", "QT_ELEITORES_SECOES_NAO_INSTALADAS"} <= cz:
            of = con.execute("""SELECT sum(QT_SECOES_NAO_INSTALADAS), sum(QT_ELEITORES_SECOES_NAO_INSTALADAS)
                                FROM (SELECT DISTINCT * EXCLUDE (__ARQUIVO, __MEMBRO, __LINHA)
                                      FROM stg_detalhe_munzona WHERE NR_TURNO = 1)""").fetchone()
    outras = r[0] - r[3]
    confere = of is not None and of[0] == r[4] and of[1] == r[5]
    nivel = "OK" if r[0] == 0 or (outras == 0 and confere) else "RESSALVA"
    texto = f"{_br(r[0])} seção(ões) com identidade violada"
    if r[3]:
        texto += (f"; {_br(r[3])} são seções NÃO INSTALADAS (aptos > 0, comparecimento e abstenção = 0) — "
                  f"no 1º turno {_br(r[4])} seções e {_br(r[5])} eleitores")
        if of is not None:
            texto += (f", contra {_br(of[0])} seções e {_br(of[1])} eleitores informados como não instalados "
                      f"no munzona oficial ({'confere' if confere else 'NÃO confere'})")
        texto += f"; outras violações: {_br(outras)}"
    rel.add("Consistência interna", "Aptos − comparecimento = abstenções", nivel, texto + ".", r[0])
    sem_comp = r[2] - r[6]
    rel.add("Consistência interna", "Seções sem detalhe / sem votos", "OK" if r[1] + r[6] == 0 else "RESSALVA",
            f"Com votos e sem detalhe: {_br(r[1])}; com detalhe e sem votos: {_br(r[2])}"
            + (f" — {_br(sem_comp)} delas sem nenhum comparecimento no turno (nada a apurar: não instalada "
               f"ou ninguém votou)" if sem_comp else "")
            + (f"; {_br(r[6])} COM comparecimento e sem votos (lacuna no arquivo de votação)" if r[6] else "")
            + ".", r[1] + r[6])


def verificar_pareamento(rel: Relatorio, con) -> None:
    st = con.execute("""SELECT STATUS_PAREAMENTO, count(*) n, sum(coalesce(APTOS_1, 0)) apt1,
                               sum(coalesce(APTOS_2, 0)) apt2 FROM secoes GROUP BY 1 ORDER BY 1""").df()
    total = int(st["n"].sum())
    pareadas = int(st.loc[st["STATUS_PAREAMENTO"] == "PAREADA", "n"].sum())
    rel.tabelas["pareamento"] = st.to_dict("records")
    nao = total - pareadas
    rel.add("Pareamento", "Seções pareadas entre turnos", "OK" if nao == 0 else "RESSALVA",
            f"{_br(pareadas)} de {_br(total)} seções ({pareadas / max(total, 1):.3%}) aparecem nos dois turnos; "
            f"{_br(nao)} aparecem em um só turno e foram PRESERVADAS na base com diagnóstico.", nao)
    diag = con.execute("""SELECT STATUS_PAREAMENTO, regexp_replace(DIAGNOSTICO_PAREAMENTO, '[0-9]+$', 'N') AS diag,
                                 count(*) n FROM secoes WHERE STATUS_PAREAMENTO <> 'PAREADA'
                          GROUP BY ALL ORDER BY n DESC""").df()
    rel.tabelas["diagnostico_nao_pareadas"] = diag.to_dict("records")
    q = con.execute("""SELECT count(*) FILTER (WHERE F_APTOS_MUDOU), count(*) FILTER (WHERE F_ELEITORADO_ALTERADO),
                              count(*) FILTER (WHERE F_APTOS_MUDOU AND D_APTOS = TTE_2 - TTE_1 AND TTE_2 + TTE_1 > 0),
                              coalesce(sum(D_APTOS), 0), count(*) FILTER (WHERE F_TRANSITO)
                       FROM secoes WHERE STATUS_PAREAMENTO = 'PAREADA'""").fetchone()
    rel.add("Pareamento", "Eleitorado das seções pareadas", "OK",
            f"{_br(q[0])} seções pareadas com aptos diferentes entre turnos (saldo {_br(q[3])}); "
            f"{_br(q[1])} acima do limiar de {cfg.LIMIAR_ELEITORADO_ESTAVEL:.0%} (excluídas das análises "
            f"estatísticas); {_br(q[2])} com a diferença igual ao saldo de transferência temporária; "
            f"{_br(q[4])} seções de voto em trânsito.")


def reconciliar_munzona(rel: Relatorio, con, c: cfg.Caminhos) -> pd.DataFrame:
    """Compara a soma das seções com os agregados oficiais por município/zona."""
    cols_vz = {r[0] for r in con.execute("DESCRIBE stg_votacao_munzona").fetchall()}
    col_votos = next(x for x in ("QT_VOTOS_NOMINAIS_VALIDOS", "QT_VOTOS_NOMINAIS", "QT_VOTOS") if x in cols_vz)
    cols_dz = {r[0] for r in con.execute("DESCRIBE stg_detalhe_munzona").fetchall()}
    for f in ("votacao_munzona", "detalhe_munzona"):
        d = deduplicar(con, f)
        if d["duplicatas_exatas_removidas"]:
            rel.add("Duplicidade", f"Duplicatas exatas em {f}", "RESSALVA",
                    f"{d['duplicatas_exatas_removidas']} removida(s).")

    # Candidatos: seção (votável) x munzona (NR_CANDIDATO), por turno/UF/município/zona
    cand = con.execute(f"""
        WITH s AS (SELECT v.NR_TURNO, v.SG_UF, v.CD_MUNICIPIO, v.NR_ZONA, v.NR_VOTAVEL AS NR, sum(v.QT_VOTOS) v
                   FROM dd_votacao_secao v JOIN votaveis t USING (NR_TURNO, NR_VOTAVEL)
                   WHERE v.NR_VOTAVEL < {cfg.NR_MIN_ESPECIAL} AND t.CATEGORIA <> 'NULO_TECNICO'
                   GROUP BY ALL),
             z AS (SELECT NR_TURNO, SG_UF, CD_MUNICIPIO, NR_ZONA, NR_CANDIDATO AS NR, sum("{col_votos}") v
                   FROM dd_votacao_munzona GROUP BY ALL)
        SELECT coalesce(s.NR_TURNO, z.NR_TURNO) NR_TURNO, coalesce(s.SG_UF, z.SG_UF) SG_UF,
               coalesce(s.CD_MUNICIPIO, z.CD_MUNICIPIO) CD_MUNICIPIO, coalesce(s.NR_ZONA, z.NR_ZONA) NR_ZONA,
               'CANDIDATO ' || coalesce(s.NR, z.NR) AS VARIAVEL,
               coalesce(s.v, 0) AS SOMA_SECOES, coalesce(z.v, 0) AS OFICIAL_MUNZONA
        FROM s FULL OUTER JOIN z USING (NR_TURNO, SG_UF, CD_MUNICIPIO, NR_ZONA, NR)""").df()

    # Quantidades do detalhe: seção x munzona
    # (rótulo, expressão na base, coluna oficial). O total oficial de nulos
    # (QT_TOTAL_VOTOS_NULOS) inclui os nulos técnicos.
    tec = "NULOS_TEC" in {r[0] for r in con.execute("DESCRIBE secao_turno").fetchall()}
    pares = [("APTOS", "APTOS", "QT_APTOS"), ("COMPARECIMENTO", "COMPARECIMENTO", "QT_COMPARECIMENTO"),
             ("ABSTENCOES", "ABSTENCOES", "QT_ABSTENCOES"), ("BRANCOS", "BRANCOS", "QT_VOTOS_BRANCOS"),
             ("NULOS", "NULOS", "QT_VOTOS_NULOS"),
             ("NULOS" + (" + NULOS_TEC" if tec else ""), "NULOS" + (" + coalesce(NULOS_TEC, 0)" if tec else ""),
              "QT_TOTAL_VOTOS_NULOS"),
             ("ANULADOS", "ANULADOS", "QT_VOTOS_ANULADOS_APU_SEP")]
    if tec:
        pares.append(("NULOS_TEC", "NULOS_TEC", "QT_VOTOS_NULOS_TECNICOS"))
    pares = [(r, a, b) for r, a, b in pares if b in cols_dz]
    partes = []
    for rot, a, b in pares:
        partes.append(con.execute(f"""
            WITH s AS (SELECT NR_TURNO, SG_UF, CD_MUNICIPIO, NR_ZONA, sum({a}) v FROM secao_turno GROUP BY ALL),
                 z AS (SELECT NR_TURNO, SG_UF, CD_MUNICIPIO, NR_ZONA, sum("{b}") v FROM dd_detalhe_munzona GROUP BY ALL)
            SELECT coalesce(s.NR_TURNO, z.NR_TURNO) NR_TURNO, coalesce(s.SG_UF, z.SG_UF) SG_UF,
                   coalesce(s.CD_MUNICIPIO, z.CD_MUNICIPIO) CD_MUNICIPIO, coalesce(s.NR_ZONA, z.NR_ZONA) NR_ZONA,
                   '{rot} x {b}' AS VARIAVEL, coalesce(s.v, 0) SOMA_SECOES, coalesce(z.v, 0) OFICIAL_MUNZONA
            FROM s FULL OUTER JOIN z USING (NR_TURNO, SG_UF, CD_MUNICIPIO, NR_ZONA)""").df())
    # Turnos sem arquivo oficial não são "reconciliados contra zero": ficam de fora,
    # com FALHA explícita (a base desse turno não tem conferência independente).
    t_vz = {int(x[0]) for x in con.execute("SELECT DISTINCT NR_TURNO FROM dd_votacao_munzona").fetchall()}
    t_dz = {int(x[0]) for x in con.execute("SELECT DISTINCT NR_TURNO FROM dd_detalhe_munzona").fetchall()}
    t_base = {int(x[0]) for x in con.execute("SELECT DISTINCT NR_TURNO FROM secao_turno").fetchall()}
    for t in sorted(t_base - (t_vz & t_dz)):
        faltam = [n for n, ts in (("votacao_candidato_munzona", t_vz), ("detalhe_votacao_munzona", t_dz))
                  if t not in ts]
        rel.add("Reconciliação oficial (munzona)", f"{t}º turno — sem agregado oficial", "FALHA",
                f"Os arquivos oficiais {', '.join(faltam)} não contêm o {t}º turno: os totais desse turno "
                "na base não podem ser conferidos de forma independente.")
    cand = cand[cand["NR_TURNO"].isin(t_vz)]
    partes = [p[p["NR_TURNO"].isin(t_dz)] for p in partes]
    rec = pd.concat([cand, *partes], ignore_index=True)
    rec["DIFERENCA"] = rec["SOMA_SECOES"] - rec["OFICIAL_MUNZONA"]

    nac = rec.groupby(["NR_TURNO", "VARIAVEL"], as_index=False)[["SOMA_SECOES", "OFICIAL_MUNZONA", "DIFERENCA"]].sum()
    nac["ZONAS_DIVERGENTES"] = rec.assign(d=rec["DIFERENCA"] != 0).groupby(["NR_TURNO", "VARIAVEL"])["d"].sum().values
    rel.tabelas["reconciliacao_munzona"] = nac.to_dict("records")

    # Para nulos, vale a definição do munzona que for equivalente
    nulos = nac[nac["VARIAVEL"].str.startswith("NULOS x")]
    if nulos["VARIAVEL"].nunique() > 1:
        melhor = nulos.groupby("VARIAVEL")["ZONAS_DIVERGENTES"].sum().idxmin()
        nac = nac[~nac["VARIAVEL"].str.startswith("NULOS x") | (nac["VARIAVEL"] == melhor)]
    n_zonas = rec[["NR_TURNO", "SG_UF", "CD_MUNICIPIO", "NR_ZONA"]].drop_duplicates().shape[0]
    for r in nac.itertuples():
        if r.DIFERENCA != 0:
            nivel = "FALHA"
        elif r.ZONAS_DIVERGENTES:
            nivel = "RESSALVA" if r.ZONAS_DIVERGENTES / n_zonas <= cfg.TOL_FRACAO_SECOES_INCONSISTENTES else "FALHA"
        else:
            nivel = "OK"
        rel.add("Reconciliação oficial (munzona)", f"{r.NR_TURNO}º turno — {r.VARIAVEL}", nivel,
                f"Soma das seções {_br(r.SOMA_SECOES)} | oficial {_br(r.OFICIAL_MUNZONA)} | "
                f"diferença {_br(r.DIFERENCA)} | zonas divergentes {_br(r.ZONAS_DIVERGENTES)}", int(r.DIFERENCA))
    div = rec[rec["DIFERENCA"] != 0]
    div.to_parquet(c.analise / "divergencias_munzona.parquet", index=False)
    return nac


def verificar_aptos_tte(rel: Relatorio, con) -> None:
    apt = con.execute("SELECT sum(APTOS_1), sum(APTOS_2) FROM secoes").fetchone()
    detalhe = (f"Aptos na base: 1º turno {_br(apt[0])}; 2º turno {_br(apt[1])}. "
               f"O TSE informa que os arquivos de resultados apresentam {_br(cfg.APTOS_INFORMADO_ARQUIVOS)} "
               f"aptos, dos quais {cfg.DUPLICADOS_TTE} são registros de transferência temporária também "
               f"vinculados à seção de origem; o quantitativo efetivo é {_br(cfg.APTOS_EFETIVO)}. "
               f"Esses 39 registros não podem ser localizados por seção nos arquivos públicos, portanto as "
               f"taxas por seção usam os aptos como publicados (efeito máximo: 39 eleitores no país).")
    rel.add("Eleitorado", "Observação dos 39 registros duplicados (TTE)", "OK", detalhe)


def comparar_referencias(rel: Relatorio, con) -> None:
    cols = {r[0] for r in con.execute("DESCRIBE secoes").fetchall()}
    nom2 = "sum(DET_VOTOS_NOMINAIS_2)" if "DET_VOTOS_NOMINAIS_2" in cols else "NULL"
    tot = con.execute("SELECT sum(LULA_1), sum(FLAVIO_1), sum(BRANCOS_1), "
                      "sum(NULOS_1) + coalesce(sum(NULOS_TEC_1), 0), "
                      f"sum(LULA_2), sum(FLAVIO_2), {nom2} FROM secoes").fetchone()
    base = {1: dict(LULA=tot[0], FLAVIO=tot[1], BRANCOS=tot[2], NULOS=tot[3]), 2: dict(LULA=tot[4], FLAVIO=tot[5])}
    linhas = []
    for t, ref in cfg.REFERENCIAS_TSE.items():
        for k, v in ref.items():
            if k == "fonte":
                continue
            b = base[t].get(k)
            linhas.append(f"{t}T {k}: base {_br(b)} x divulgado {_br(v)} (dif. {_br(b - v)})" if b is not None
                          else f"{t}T {k}: AUSENTE na base (arquivo por seção sem esse turno) x divulgado {_br(v)}")
    ref2 = cfg.REFERENCIAS_TSE.get(2, {})
    if tot[6] is not None and "LULA" in ref2 and "FLAVIO" in ref2:
        soma = ref2["LULA"] + ref2["FLAVIO"]
        linhas.append(f"2T votos nominais no detalhe por seção {_br(tot[6])} x Lula + Flávio divulgados "
                      f"{_br(soma)} (dif. {_br(tot[6] - soma)})")
    rel.add("Referência pública (informativa)", "Números divulgados em notícias do TSE", "OK",
            " · ".join(linhas) + ". Divulgações parciais podem diferir dos arquivos finais; a reconciliação "
            "formal é contra os arquivos munzona.")


# ===========================================================================
# Validação independente por amostra (csv da biblioteca padrão)
# ===========================================================================
def _ler_secoes_csv(zip_path: Path, chaves: set, fonte: str) -> dict:
    """Relê do ZIP original apenas as linhas das seções da amostra."""
    out: dict = {}
    with extract.Origem(zip_path) as zf:
        lidos, _ = extract.membros_csv(zf)
        for m in lidos:
            with zf.abrir(m) as bfh:
                fh = io.TextIOWrapper(bfh, encoding="latin-1", newline="")
                rd = csv.reader(fh, delimiter=";", quotechar='"')
                cab = next(rd)
                ix = {n: i for i, n in enumerate(cab)}
                for row in rd:
                    try:
                        k = (int(row[ix["NR_TURNO"]]), row[ix["SG_UF"]], int(row[ix["CD_MUNICIPIO"]]),
                             int(row[ix["NR_ZONA"]]), int(row[ix["NR_SECAO"]]))
                    except (ValueError, KeyError):
                        continue
                    if k[1:] not in chaves:
                        continue
                    if "CD_CARGO" in ix and row[ix["CD_CARGO"]].strip() not in ("1", "01"):
                        continue
                    d = out.setdefault(k, {})
                    if fonte == "votacao_secao":
                        nr, v = int(row[ix["NR_VOTAVEL"]]), int(row[ix["QT_VOTOS"]])
                        # Mapa FIXO de códigos (a base classifica pelo nome): se o TSE
                        # mudar o significado de um código, a divergência aparece aqui.
                        cat = {cfg.NR_LULA: "LULA", cfg.NR_FLAVIO: "FLAVIO", 95: "BRANCOS",
                               96: "NULOS", 97: "ANULADOS"}.get(nr)
                        if cat is None:
                            cat = "OUTROS" if nr < cfg.NR_MIN_ESPECIAL else "ESP_DESC"
                        if tuple(row) in d.get("__vistas", set()):
                            continue  # duplicata exata: mesma política da base
                        d.setdefault("__vistas", set()).add(tuple(row))
                        d[cat] = d.get(cat, 0) + v
                        d["VOTOS_TOTAL"] = d.get("VOTOS_TOTAL", 0) + v
                        if nr < cfg.NR_MIN_ESPECIAL and nr not in (cfg.NR_LULA, cfg.NR_FLAVIO):
                            d[f"C{nr}"] = d.get(f"C{nr}", 0) + v
                    else:
                        if tuple(row) in d.get("__vistas", set()):
                            continue
                        d.setdefault("__vistas", set()).add(tuple(row))
                        for col, nome_base in (("QT_APTOS", "APTOS"), ("QT_COMPARECIMENTO", "COMPARECIMENTO"),
                                               ("QT_ABSTENCOES", "ABSTENCOES")):
                            if col in ix:
                                d[nome_base] = d.get(nome_base, 0) + int(row[ix[col]])
    return out


def validar_amostra(rel: Relatorio, con, zips: dict, n: int = cfg.N_AMOSTRA_VALIDACAO) -> pd.DataFrame:
    rng = np.random.default_rng(cfg.SEMENTE)
    sec = con.execute("SELECT SG_UF, CD_MUNICIPIO, NR_ZONA, NR_SECAO, abs(CONTRIB_MARGEM) c FROM secoes").df()
    aleat = sec.sample(n=min(n, len(sec)), random_state=int(rng.integers(1e9)))
    maiores = sec.nlargest(min(50, len(sec)), "c")   # inclui as que mais pesam na margem
    amostra = pd.concat([aleat, maiores]).drop_duplicates(["SG_UF", "CD_MUNICIPIO", "NR_ZONA", "NR_SECAO"])
    chaves = set(map(tuple, amostra[["SG_UF", "CD_MUNICIPIO", "NR_ZONA", "NR_SECAO"]].astype(object).values))
    chaves = {(a, int(b), int(c_), int(d)) for a, b, c_, d in chaves}

    log.info("Validação independente: relendo %d seções dos ZIPs originais...", len(chaves))
    votos = _ler_secoes_csv(zips["votacao_secao"], chaves, "votacao_secao")
    det = _ler_secoes_csv(zips["detalhe_secao"], chaves, "detalhe_secao")

    con.register("amostra_df", amostra)
    base = con.execute("""SELECT s.* FROM secoes s JOIN amostra_df a USING (SG_UF, CD_MUNICIPIO, NR_ZONA, NR_SECAO)""").df()
    con.unregister("amostra_df")
    linhas = []
    for r in base.itertuples(index=False):
        for t in (1, 2):
            k = (t, r.SG_UF, int(r.CD_MUNICIPIO), int(r.NR_ZONA), int(r.NR_SECAO))
            v, d = votos.get(k, {}), det.get(k, {})
            cands = [c[:-2] for c in base.columns if re.fullmatch(r"C\d+_1", c)] if t == 1 else []
            for var in ["LULA", "FLAVIO", "OUTROS", "BRANCOS", "NULOS", "ANULADOS", "ESP_DESC", "VOTOS_TOTAL",
                        "APTOS", "COMPARECIMENTO", "ABSTENCOES"] + cands:
                b = getattr(r, f"{var}_{t}")
                if var == "OUTROS":  # o leitor independente não conhece a validade oficial das candidaturas
                    nt = getattr(r, f"NULOS_TEC_{t}", 0)
                    b = (0 if pd.isna(b) else b) + (0 if pd.isna(nt) else nt) if not (pd.isna(b) and pd.isna(nt)) else b
                o = (d if var in ("APTOS", "COMPARECIMENTO", "ABSTENCOES") else v).get(var)
                if (pd.isna(b) or b is None) and not (v or d):
                    continue  # seção inexistente neste turno nos dois lados
                b = 0 if pd.isna(b) else int(b)
                o = 0 if o is None else int(o)
                linhas.append(dict(CHAVE_SECAO=r.CHAVE_SECAO, NR_TURNO=t, VARIAVEL=var, BASE=b, ORIGINAL=o,
                                   CONFERE=b == o))
    res = pd.DataFrame(linhas)
    erros = res[~res["CONFERE"]] if len(res) else res
    rel.tabelas["validacao_amostra_erros"] = erros.head(50).to_dict("records")
    rel.add("Validação independente", "Amostra relida dos ZIPs originais (módulo csv)",
            "FALHA" if len(erros) else "OK",
            f"{len(chaves)} seções ({len(aleat)} aleatórias + as 50 de maior peso na margem), "
            f"{len(res)} comparações valor a valor; divergências: {len(erros)}.", int(len(erros)))
    return res


# ===========================================================================
# Orquestração e saída
# ===========================================================================
def gerar_relatorio(con, c: cfg.Caminhos, auditorias: dict, info_base: dict, zips: dict,
                    validar: bool = True) -> dict:
    rel = Relatorio()
    verificar_esquema(rel, auditorias, c.modo)
    verificar_votaveis(rel, con)
    verificar_duplicidades(rel, info_base, con)
    verificar_consistencia_interna(rel, con)
    verificar_pareamento(rel, con)
    reconciliar_munzona(rel, con, c)
    verificar_aptos_tte(rel, con)
    if c.modo == "real":
        comparar_referencias(rel, con)
    if validar:
        validar_amostra(rel, con, zips)
    else:
        rel.add("Validação independente", "Amostra relida dos ZIPs originais", "RESSALVA",
                "Não executada nesta rodada (--sem-validacao).")

    saida = {"status": rel.status, "modo": c.modo, "gerado_em": datetime.now().isoformat(timespec="seconds"),
             "fontes": {f: {k: a[k] for k in ("arquivo", "tamanho_mb", "membros_lidos", "linhas_lidas",
                                               "linhas_staging", "turnos", "geracao", "colunas_staging",
                                               "colunas_ignoradas")}
                        for f, a in auditorias.items()},
             "itens": rel.itens, "tabelas": rel.tabelas}
    c.qualidade_json.write_text(json.dumps(saida, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    c.qualidade_md.write_text(_markdown(saida), encoding="utf-8")
    log.info("Relatório de qualidade: %s (%s)", rel.status, c.qualidade_md)
    return saida


def _markdown(s: dict) -> str:
    icone = {"OK": "✅", "RESSALVA": "⚠️", "FALHA": "❌"}
    out = [f"# Relatório de qualidade — modo {s['modo'].upper()}", "",
           f"**Status: {s['status']}** · gerado em {s['gerado_em']}", ""]
    if s["modo"] == "demo":
        out += ["> Dados SINTÉTICOS de demonstração. Nada aqui é resultado eleitoral.", ""]
    out += ["## Fontes lidas", "", "| Fonte | Arquivo | Linhas lidas | Linhas (Presidente) | Turnos | Geração |",
            "|---|---|---|---|---|---|"]
    for f, a in s["fontes"].items():
        out.append(f"| {f} | {a['arquivo']} | {_br(a['linhas_lidas'])} | {_br(a['linhas_staging'])} | "
                   f"{a['turnos']} | {', '.join(a['geracao'])} |")
    ordem = list(dict.fromkeys(i["grupo"] for i in s["itens"]))
    grupo = None
    for i in sorted(s["itens"], key=lambda i: ordem.index(i["grupo"])):
        if i["grupo"] != grupo:
            grupo = i["grupo"]
            out += ["", f"## {grupo}", ""]
        out.append(f"- {icone[i['nivel']]} **{i['verificacao']}** — {i['detalhe']}")
    return "\n".join(out) + "\n"
