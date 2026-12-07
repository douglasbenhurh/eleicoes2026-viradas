"""
transform.py — ETAPAS 2 e 3: BASE COMPARATIVA URNA A URNA (DuckDB)

Fase 2 — o que mudou em relação à versão anterior:
  * Base montada em DuckDB a partir do staging (linhas brutas), sem carregar
    tudo no pandas.
  * Duplicatas EXATAS são removidas e contadas; chaves repetidas com valores
    diferentes são mantidas (somadas) e marcadas como conflito.
  * Cada candidato eliminado no 1º turno tem a própria coluna (C<número>_1).
  * Brancos (95), nulos (96) e anulados em separado (97) ficam separados — a
    classificação é feita pelo NOME do votável no arquivo, não por código fixo.
  * FULL OUTER JOIN entre turnos: seções presentes em um só turno são
    PRESERVADAS, com status e diagnóstico (seção agregada, criada etc.).
  * Todas as agregações (local, zona, município, UF, Brasil) são derivadas da
    base por seção e incluem TODAS as seções de cada turno, de modo que os
    totais batem com os oficiais; a parcela pareada é informada à parte.

Convenção de colunas: sufixo _1 = 1º turno, _2 = 2º turno, D_ = diferença
(2T − 1T). Prefixos de percentual indicam o DENOMINADOR:
  PA_ = % dos aptos · PC_ = % do comparecimento · PV_ = % dos votos válidos
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

import duckdb
import pandas as pd

import config as cfg

log = logging.getLogger(__name__)

K = ["SG_UF", "CD_MUNICIPIO", "NR_ZONA", "NR_SECAO"]
KT = ["NR_TURNO"] + K
COLS_SEM_CONTEUDO = ("__ARQUIVO", "__MEMBRO", "__LINHA")


def conectar(c: cfg.Caminhos, retomar: bool = False) -> duckdb.DuckDBPyConnection:
    """Conexão DuckDB (em arquivo) com views sobre o staging.

    retomar=True reabre o banco de trabalho existente em vez de recriá-lo; junto
    com construir_base(..., retomar=True) permite continuar uma construção
    interrompida (máquinas com pouca memória ou execuções com limite de tempo).
    O diretório de trabalho pode ser movido com ELEICOES_TRABALHO_DIR (útil quando
    a pasta do projeto não permite apagar arquivos temporários).
    """
    # Banco em arquivo (não em memória): tabelas intermediárias podem ir para o disco,
    # o que mantém o uso de RAM limitado mesmo com ~500 mil seções e milhões de linhas.
    trab = cfg.trabalho_dir(c)
    trab.mkdir(parents=True, exist_ok=True)
    arq = trab / "trabalho.duckdb"
    if not retomar:
        for p in (arq, arq.with_suffix(".duckdb.wal")):
            p.unlink(missing_ok=True)
    con = duckdb.connect(str(arq))
    con.execute(f"SET memory_limit = '{cfg.DUCKDB_MEMORIA}'")
    if cfg.DUCKDB_THREADS:
        con.execute(f"SET threads = {int(cfg.DUCKDB_THREADS)}")
    con.execute(f"SET temp_directory = '{(trab / 'tmp').as_posix()}'")
    con.execute("SET preserve_insertion_order = false")
    for p in c.staging.glob("*.parquet"):
        con.execute(f"CREATE OR REPLACE VIEW stg_{p.stem} AS SELECT * FROM read_parquet('{p.as_posix()}')")
    return con


def _colunas(con, tabela: str) -> list[str]:
    return [r[0] for r in con.execute(f"DESCRIBE {tabela}").fetchall()]


def _criar(con, nome: str, select: str, retomar: bool = False, tipo: str = "TABLE") -> None:
    """CREATE OR REPLACE <tipo> nome AS select — pulado se retomar e a tabela já existe."""
    if retomar and tipo == "TABLE" and _existe(con, nome):
        log.info("Retomando: %s já existe", nome)
        return
    t0 = time.time()
    outro = "VIEW" if tipo == "TABLE" else "TABLE"
    tipos = {r[0] for r in con.execute(
        "SELECT table_type FROM information_schema.tables WHERE table_name = ?", [nome]).fetchall()}
    if ("VIEW" if outro == "VIEW" else "BASE TABLE") in tipos:   # objeto antigo de outro tipo
        con.execute(f"DROP {outro} {nome}")
    con.execute(f"CREATE OR REPLACE {tipo} {nome} AS {select}")
    log.info("%s %s criada em %.1fs", tipo.lower(), nome, time.time() - t0)


def _existe(con, tabela: str) -> bool:
    return bool(con.execute(
        "SELECT count(*) FROM information_schema.tables WHERE table_name = ?", [tabela]).fetchone()[0])


# ===========================================================================
# 2.1 Deduplicação com contagem
# ===========================================================================
def deduplicar(con, fonte: str, retomar: bool = False) -> dict:
    """Cria a tabela `dd_<fonte>` sem duplicatas exatas. Devolve contagens."""
    cols = [c for c in _colunas(con, f"stg_{fonte}") if c not in COLS_SEM_CONTEUDO]
    lista = ", ".join(f'"{c}"' for c in cols)
    _criar(con, f"dd_{fonte}", f"""
        SELECT {lista}, min(__ARQUIVO) AS __ARQUIVO, min(__MEMBRO) AS __MEMBRO,
               min(__LINHA) AS __LINHA, count(*) AS __N_COPIAS
        FROM stg_{fonte} GROUP BY ALL""", retomar)
    brutas = con.execute(f"SELECT count(*) FROM stg_{fonte}").fetchone()[0]
    unicas = con.execute(f"SELECT count(*) FROM dd_{fonte}").fetchone()[0]
    exemplos = con.execute(f"""SELECT {", ".join(c for c in ['NR_TURNO'] + K if c in cols)},
                                      __MEMBRO, __LINHA, __N_COPIAS
                               FROM dd_{fonte} WHERE __N_COPIAS > 1 LIMIT 10""").df()
    return {"linhas_brutas": int(brutas), "linhas_unicas": int(unicas),
            "duplicatas_exatas_removidas": int(brutas - unicas),
            "exemplos": exemplos.to_dict("records")}


# ===========================================================================
# 2.2 Classificação dos votáveis (pelo nome que está no arquivo)
# ===========================================================================
def classificar_votaveis(con) -> pd.DataFrame:
    """Tabela de votáveis por turno com categoria e totais (vai para a base)."""
    df = con.execute("""
        SELECT NR_TURNO, NR_VOTAVEL, string_agg(DISTINCT NM_VOTAVEL, ' | ') AS NM_VOTAVEL,
               count(DISTINCT NM_VOTAVEL) AS N_NOMES, sum(QT_VOTOS) AS VOTOS,
               count(DISTINCT (SG_UF, CD_MUNICIPIO, NR_ZONA, NR_SECAO)) AS N_SECOES
        FROM dd_votacao_secao GROUP BY ALL ORDER BY NR_TURNO, VOTOS DESC""").df()

    def cat(r):
        nome = str(r.NM_VOTAVEL).upper()
        if r.NR_VOTAVEL == cfg.NR_LULA:
            return "LULA"
        if r.NR_VOTAVEL == cfg.NR_FLAVIO:
            return "FLAVIO"
        if r.NR_VOTAVEL < cfg.NR_MIN_ESPECIAL:
            return "CANDIDATO"
        if "BRANCO" in nome:
            return "BRANCO"
        if "ANULADO" in nome:
            return "ANULADO"
        if "NULO" in nome:
            return "NULO"
        return "ESPECIAL_DESCONHECIDO"
    df["CATEGORIA"] = df.apply(cat, axis=1)
    # Votos nominais em candidatura sem validade oficial (indeferida, cancelada...)
    # são NULOS TÉCNICOS: o TSE não os soma aos válidos. Fonte da validade: o
    # arquivo oficial votacao_candidato_munzona (QT_VOTOS_NOMINAIS_VALIDOS),
    # apenas para turnos que ele contém.
    df["VALIDO_OFICIAL"] = pd.NA
    if "stg_votacao_munzona" in _views(con):
        cz = _colunas(con, "stg_votacao_munzona")
        col = "QT_VOTOS_NOMINAIS_VALIDOS" if "QT_VOTOS_NOMINAIS_VALIDOS" in cz else "QT_VOTOS_NOMINAIS"
        of = con.execute(f"""SELECT NR_TURNO, NR_CANDIDATO AS NR_VOTAVEL, sum("{col}") AS V
                             FROM stg_votacao_munzona GROUP BY ALL""").df()
        turnos_of = set(of["NR_TURNO"].astype(int))
        validos = {(int(r.NR_TURNO), int(r.NR_VOTAVEL)) for r in of.itertuples() if (r.V or 0) > 0}
        for i, r in df.iterrows():
            if int(r.NR_TURNO) in turnos_of and r.NR_VOTAVEL < cfg.NR_MIN_ESPECIAL:
                ok = (int(r.NR_TURNO), int(r.NR_VOTAVEL)) in validos
                df.at[i, "VALIDO_OFICIAL"] = ok
                if not ok and r.CATEGORIA == "CANDIDATO":
                    df.at[i, "CATEGORIA"] = "NULO_TECNICO"
    df["NOME_CONFERE"] = True
    for nr, padrao in ((cfg.NR_LULA, cfg.PADRAO_NOME_LULA), (cfg.NR_FLAVIO, cfg.PADRAO_NOME_FLAVIO)):
        m = df["NR_VOTAVEL"] == nr
        df.loc[m, "NOME_CONFERE"] = df.loc[m, "NM_VOTAVEL"].str.upper().str.contains(padrao, regex=True)
    con.register("votaveis_df", df)
    con.execute("CREATE OR REPLACE TABLE votaveis AS SELECT * FROM votaveis_df")
    con.unregister("votaveis_df")
    return df


# ===========================================================================
# 2.3 Uma linha por seção x turno
# ===========================================================================
def _tabela_turno(con, eliminados: list[int], retomar: bool = False) -> None:
    """votos_turno: votos por categoria + candidatos eliminados por seção x turno.

    Feito em duas agregações (seção x votável, depois seção) e um turno por vez:
    evita COUNT(DISTINCT) por grupo e reduz pela metade a memória/disco temporário
    necessários (o arquivo com os dois turnos tem ~5,7 milhões de linhas).
    """
    cols = _colunas(con, "dd_votacao_secao")
    txt = lambda c: f"any_value(v.{c})" if c in cols else "NULL"
    cand = ",\n".join(
        f"coalesce(sum(CASE WHEN p.NR_VOTAVEL = {nr} THEN p.V END), 0) AS C{nr}" for nr in eliminados)
    cat = lambda c, nome: f"coalesce(sum(CASE WHEN p.CATEGORIA = '{c}' THEN p.V END), 0) AS {nome}"
    turnos = [int(x[0]) for x in con.execute(
        "SELECT DISTINCT NR_TURNO FROM dd_votacao_secao ORDER BY 1").fetchall()]
    for t in turnos:
        _criar(con, f"votos_turno_{t}", f"""
            WITH p AS (  -- seção x votável
                SELECT v.NR_TURNO, v.SG_UF, v.CD_MUNICIPIO, v.NR_ZONA, v.NR_SECAO, v.NR_VOTAVEL,
                       any_value(k.CATEGORIA) AS CATEGORIA, sum(v.QT_VOTOS) AS V, count(*) AS N,
                       max(v.__N_COPIAS) AS MAX_COPIAS, min(v.__LINHA) AS LMIN, max(v.__LINHA) AS LMAX,
                       any_value(v.__MEMBRO) AS MEMBRO, any_value(v.NM_MUNICIPIO) AS NM_MUNICIPIO,
                       {txt("NR_LOCAL_VOTACAO")} AS NR_LOCAL_VOTACAO, {txt("NM_LOCAL_VOTACAO")} AS NM_LOCAL_VOTACAO,
                       {txt("DS_ENDERECO")} AS DS_ENDERECO
                FROM dd_votacao_secao v
                JOIN votaveis k ON k.NR_TURNO = v.NR_TURNO AND k.NR_VOTAVEL = v.NR_VOTAVEL
                WHERE v.NR_TURNO = {t}
                GROUP BY v.NR_TURNO, v.SG_UF, v.CD_MUNICIPIO, v.NR_ZONA, v.NR_SECAO, v.NR_VOTAVEL)
            SELECT p.NR_TURNO, p.SG_UF, p.CD_MUNICIPIO, p.NR_ZONA, p.NR_SECAO,
                   any_value(p.NM_MUNICIPIO) AS NM_MUNICIPIO, any_value(p.NR_LOCAL_VOTACAO) AS NR_LOCAL_VOTACAO,
                   any_value(p.NM_LOCAL_VOTACAO) AS NM_LOCAL_VOTACAO, any_value(p.DS_ENDERECO) AS DS_ENDERECO,
                   {cat("LULA", "LULA")}, {cat("FLAVIO", "FLAVIO")}, {cat("CANDIDATO", "OUTROS")},
                   {cat("BRANCO", "BRANCOS")}, {cat("NULO", "NULOS")}, {cat("NULO_TECNICO", "NULOS_TEC")},
                   {cat("ANULADO", "ANULADOS")}, {cat("ESPECIAL_DESCONHECIDO", "ESP_DESC")},
                   sum(p.V) AS VOTOS_TOTAL,
                   sum(p.N) AS N_LINHAS_VOTOS,
                   max(p.MAX_COPIAS) AS MAX_COPIAS,
                   sum(p.N) - count(*) AS N_VOTAVEIS_REPETIDOS,
                   min(p.LMIN) AS LINHA_VOTOS_MIN, max(p.LMAX) AS LINHA_VOTOS_MAX,
                   any_value(p.MEMBRO) AS MEMBRO_VOTOS
                   {"," if cand else ""}{cand}
            FROM p
            GROUP BY p.NR_TURNO, p.SG_UF, p.CD_MUNICIPIO, p.NR_ZONA, p.NR_SECAO""", retomar)
    _criar(con, "votos_turno", " UNION ALL ".join(f"SELECT * FROM votos_turno_{t}" for t in turnos),
           tipo="VIEW")

    # Detalhe: aptos, comparecimento, abstenção e demais quantidades oficiais
    cols_det = _colunas(con, "dd_detalhe_secao")
    qts = [c for c in cols_det if c.startswith("QT_")]
    renome = {"QT_APTOS": "APTOS", "QT_COMPARECIMENTO": "COMPARECIMENTO", "QT_ABSTENCOES": "ABSTENCOES"}
    soma = ",\n".join(f'sum("{c}") AS {renome.get(c, "DET_" + c[3:])}' for c in qts)
    transito = ("max(ST_VOTO_EM_TRANSITO) AS ST_VOTO_EM_TRANSITO" if "ST_VOTO_EM_TRANSITO" in cols_det
                else "CAST(NULL AS VARCHAR) AS ST_VOTO_EM_TRANSITO")
    _criar(con, "detalhe_turno", f"""
        SELECT NR_TURNO, SG_UF, CD_MUNICIPIO, NR_ZONA, NR_SECAO, {soma}, {transito},
               count(*) AS N_LINHAS_DETALHE, min(__LINHA) AS LINHA_DETALHE,
               any_value(__MEMBRO) AS MEMBRO_DETALHE
        FROM dd_detalhe_secao GROUP BY ALL""", retomar)
    if "ABSTENCOES" not in _colunas(con, "detalhe_turno"):
        con.execute("ALTER TABLE detalhe_turno ADD COLUMN ABSTENCOES BIGINT")
        con.execute("UPDATE detalhe_turno SET ABSTENCOES = APTOS - COMPARECIMENTO")


# ===========================================================================
# 2.4 Base por seção (FULL OUTER JOIN entre turnos)
# ===========================================================================
COLS_ABS = ["LULA", "FLAVIO", "OUTROS", "BRANCOS", "NULOS", "NULOS_TEC", "ANULADOS", "ESP_DESC",
            "VOTOS_TOTAL", "APTOS", "COMPARECIMENTO", "ABSTENCOES"]


def construir_base(con, c: cfg.Caminhos, retomar: bool = False) -> dict:
    """Monta e grava a base por seção. Devolve informações para o relatório.

    Tabelas intermediárias pesadas são materializadas (pontos de retomada);
    etapas que só acrescentam colunas são views, avaliadas numa única passada.
    """
    info = {"dedup": {f: deduplicar(con, f, retomar) for f in ("votacao_secao", "detalhe_secao")}}
    vot = classificar_votaveis(con)
    eliminados = vot.query("NR_TURNO == 1 and CATEGORIA == 'CANDIDATO'")["NR_VOTAVEL"].astype(int).tolist()
    info["eliminados"] = eliminados
    _tabela_turno(con, eliminados, retomar)

    # Seção x turno = união de quem aparece em votos OU detalhe
    _criar(con, "secao_turno", """
        SELECT coalesce(v.NR_TURNO, d.NR_TURNO) AS NR_TURNO, coalesce(v.SG_UF, d.SG_UF) AS SG_UF,
               coalesce(v.CD_MUNICIPIO, d.CD_MUNICIPIO) AS CD_MUNICIPIO,
               coalesce(v.NR_ZONA, d.NR_ZONA) AS NR_ZONA, coalesce(v.NR_SECAO, d.NR_SECAO) AS NR_SECAO,
               v.* EXCLUDE (NR_TURNO, SG_UF, CD_MUNICIPIO, NR_ZONA, NR_SECAO),
               d.* EXCLUDE (NR_TURNO, SG_UF, CD_MUNICIPIO, NR_ZONA, NR_SECAO),
               v.NR_TURNO IS NOT NULL AS TEM_VOTOS, d.NR_TURNO IS NOT NULL AS TEM_DETALHE
        FROM votos_turno v FULL OUTER JOIN detalhe_turno d USING (NR_TURNO, SG_UF, CD_MUNICIPIO, NR_ZONA, NR_SECAO)""",
           retomar)

    cols_st = [x for x in _colunas(con, "secao_turno") if x not in KT]
    sel = lambda t, a: ", ".join(f'{a}."{x}" AS "{x}_{t}"' for x in cols_st)

    # Locais de votação e TTE (opcionais)
    views = _views(con)
    tem_locais = "stg_locais_votacao" in views
    tem_tte = "stg_tte_secao" in views
    info["tem_locais"], info["tem_tte"] = tem_locais, tem_tte
    if not (retomar and _existe(con, "locais_turno")):
        _preparar_locais(con, tem_locais)
    if not (retomar and _existe(con, "tte_secao")):
        _preparar_tte(con, tem_tte)

    _criar(con, "secoes_bruta", f"""
        SELECT coalesce(a.SG_UF, b.SG_UF) AS SG_UF, coalesce(a.CD_MUNICIPIO, b.CD_MUNICIPIO) AS CD_MUNICIPIO,
               coalesce(a.NR_ZONA, b.NR_ZONA) AS NR_ZONA, coalesce(a.NR_SECAO, b.NR_SECAO) AS NR_SECAO,
               CASE WHEN a.SG_UF IS NOT NULL AND b.SG_UF IS NOT NULL THEN 'PAREADA'
                    WHEN a.SG_UF IS NOT NULL THEN 'SO_1T' ELSE 'SO_2T' END AS STATUS_PAREAMENTO,
               {sel(1, "a")}, {sel(2, "b")}
        FROM (SELECT * FROM secao_turno WHERE NR_TURNO = 1) a
        FULL OUTER JOIN (SELECT * FROM secao_turno WHERE NR_TURNO = 2) b
        USING (SG_UF, CD_MUNICIPIO, NR_ZONA, NR_SECAO)""", retomar)

    # Enriquecimento: nomes, local, diagnóstico de não pareadas, TTE, flags
    lim = cfg.LIMIAR_ELEITORADO_ESTAVEL
    _criar(con, "secoes_enr", f"""
        SELECT s.*,
          coalesce(s.NM_MUNICIPIO_1, s.NM_MUNICIPIO_2) AS NM_MUNICIPIO,
          coalesce(s.NR_LOCAL_VOTACAO_1, s.NR_LOCAL_VOTACAO_2, l1.NR_LOCAL_VOTACAO, l2.NR_LOCAL_VOTACAO) AS NR_LOCAL_VOTACAO,
          coalesce(s.NM_LOCAL_VOTACAO_1, s.NM_LOCAL_VOTACAO_2, l1.NM_LOCAL_VOTACAO, l2.NM_LOCAL_VOTACAO) AS NM_LOCAL_VOTACAO,
          coalesce(s.DS_ENDERECO_1, s.DS_ENDERECO_2, l1.DS_ENDERECO, l2.DS_ENDERECO) AS DS_ENDERECO,
          coalesce(l1.NR_LATITUDE, l2.NR_LATITUDE) AS LAT_LOCAL,
          coalesce(l1.NR_LONGITUDE, l2.NR_LONGITUDE) AS LON_LOCAL,
          l1.TIPO_SECAO AS TIPO_SECAO_1, l2.TIPO_SECAO AS TIPO_SECAO_2,
          l1.NR_SECAO_PRINCIPAL AS SECAO_PRINCIPAL_1, l2.NR_SECAO_PRINCIPAL AS SECAO_PRINCIPAL_2,
          coalesce(t.TTE_1, 0) AS TTE_1, coalesce(t.TTE_2, 0) AS TTE_2,
          CASE
            WHEN s.STATUS_PAREAMENTO = 'PAREADA' THEN NULL
            WHEN s.STATUS_PAREAMENTO = 'SO_1T' AND l2.TIPO_SECAO ILIKE '%agreg%'
                 THEN 'Agregada no 2º turno à seção ' || l2.NR_SECAO_PRINCIPAL
            WHEN s.STATUS_PAREAMENTO = 'SO_2T' AND l1.TIPO_SECAO ILIKE '%agreg%'
                 THEN 'Estava agregada no 1º turno à seção ' || l1.NR_SECAO_PRINCIPAL
            WHEN s.STATUS_PAREAMENTO = 'SO_1T' AND {tem_locais} AND l2.NR_SECAO IS NULL
                 THEN 'Ausente do cadastro de locais do 2º turno'
            WHEN s.STATUS_PAREAMENTO = 'SO_2T' AND {tem_locais} AND l1.NR_SECAO IS NULL
                 THEN 'Ausente do cadastro de locais do 1º turno (seção criada/instalada só no 2º turno)'
            WHEN {tem_locais} THEN 'Presente no cadastro dos dois turnos, mas sem resultado em um deles'
            ELSE 'Sem diagnóstico (arquivo de locais de votação não disponível)'
          END AS DIAGNOSTICO_PAREAMENTO
        FROM secoes_bruta s
        LEFT JOIN locais_turno l1 ON l1.NR_TURNO = 1 AND l1.SG_UF = s.SG_UF AND l1.CD_MUNICIPIO = s.CD_MUNICIPIO
             AND l1.NR_ZONA = s.NR_ZONA AND l1.NR_SECAO = s.NR_SECAO
        LEFT JOIN locais_turno l2 ON l2.NR_TURNO = 2 AND l2.SG_UF = s.SG_UF AND l2.CD_MUNICIPIO = s.CD_MUNICIPIO
             AND l2.NR_ZONA = s.NR_ZONA AND l2.NR_SECAO = s.NR_SECAO
        LEFT JOIN tte_secao t ON t.SG_UF = s.SG_UF AND t.CD_MUNICIPIO = s.CD_MUNICIPIO
             AND t.NR_ZONA = s.NR_ZONA AND t.NR_SECAO = s.NR_SECAO""", tipo="VIEW")

    # Flags de qualidade + chave legível
    _criar(con, "secoes_flags", f"""
        SELECT *,
          SG_UF || '-' || lpad(CAST(CD_MUNICIPIO AS VARCHAR), 5, '0') || '-' ||
            lpad(CAST(NR_ZONA AS VARCHAR), 4, '0') || '-' || lpad(CAST(NR_SECAO AS VARCHAR), 4, '0') AS CHAVE_SECAO,
          (coalesce(TEM_VOTOS_1, false) AND NOT coalesce(TEM_DETALHE_1, false))
            OR (coalesce(TEM_VOTOS_2, false) AND NOT coalesce(TEM_DETALHE_2, false)) AS F_SEM_DETALHE,
          (coalesce(TEM_DETALHE_1, false) AND NOT coalesce(TEM_VOTOS_1, false))
            OR (coalesce(TEM_DETALHE_2, false) AND NOT coalesce(TEM_VOTOS_2, false)) AS F_SEM_VOTOS,
          coalesce(VOTOS_TOTAL_1 <> COMPARECIMENTO_1, false) OR coalesce(VOTOS_TOTAL_2 <> COMPARECIMENTO_2, false)
            AS F_VOTOS_DIF_COMPARECIMENTO,
          coalesce(APTOS_1 - COMPARECIMENTO_1 <> ABSTENCOES_1, false)
            OR coalesce(APTOS_2 - COMPARECIMENTO_2 <> ABSTENCOES_2, false) AS F_ABSTENCAO_INCONSISTENTE,
          coalesce(N_LINHAS_DETALHE_1 > 1, false) OR coalesce(N_LINHAS_DETALHE_2 > 1, false) AS F_DETALHE_CONFLITANTE,
          coalesce(N_VOTAVEIS_REPETIDOS_1 > 0, false) OR coalesce(N_VOTAVEIS_REPETIDOS_2 > 0, false) AS F_VOTAVEL_REPETIDO,
          coalesce(ESP_DESC_1, 0) + coalesce(ESP_DESC_2, 0) > 0 AS F_CATEGORIA_DESCONHECIDA,
          coalesce(OUTROS_2, 0) > 0 AS F_OUTRO_CANDIDATO_NO_2T,
          coalesce(APTOS_2 <> APTOS_1, false) AS F_APTOS_MUDOU,
          coalesce(abs(APTOS_2 - APTOS_1) > {lim} * greatest(APTOS_1, 1), false) AS F_ELEITORADO_ALTERADO,
          coalesce(ST_VOTO_EM_TRANSITO_1 = 'S' OR ST_VOTO_EM_TRANSITO_2 = 'S', false) AS F_TRANSITO,
          SG_UF IN ({", ".join(repr(u) for u in cfg.UFS_EXCLUIR_MAPA)}) AS F_EXTERIOR
        FROM secoes_enr""", tipo="VIEW")
    _criar(con, "secoes_q", """
        SELECT *,
          STATUS_PAREAMENTO = 'PAREADA' AND NOT F_SEM_DETALHE AND NOT F_SEM_VOTOS
            AND NOT F_VOTOS_DIF_COMPARECIMENTO AND NOT F_DETALHE_CONFLITANTE
            AND NOT F_CATEGORIA_DESCONHECIDA AS COMPARAVEL,
          CASE
            WHEN STATUS_PAREAMENTO <> 'PAREADA' THEN 'Não pareada'
            WHEN F_SEM_DETALHE OR F_SEM_VOTOS OR F_VOTOS_DIF_COMPARECIMENTO
                 OR F_DETALHE_CONFLITANTE OR F_CATEGORIA_DESCONHECIDA THEN 'Pareada com inconsistência'
            WHEN F_ELEITORADO_ALTERADO THEN 'Pareada — eleitorado alterado'
            WHEN F_APTOS_MUDOU THEN 'Pareada — pequena variação de aptos'
            ELSE 'Pareada — comparação direta'
          END AS QUALIDADE_COMPARACAO
        FROM secoes_flags""", tipo="VIEW")
    _criar(con, "secoes_q2", "SELECT *, COMPARAVEL AND NOT F_ELEITORADO_ALTERADO AS ESTAVEL FROM secoes_q",
           tipo="VIEW")

    # Métricas (materializa toda a cadeia de views numa única passada)
    if not (retomar and _existe(con, "secoes")):
        _criar(con, "secoes_m", f"SELECT *, {sql_metricas(eliminados)} FROM secoes_q2", retomar)
    # Faixa de tamanho da seção (quintis nacionais de aptos) — para comparar portes semelhantes
    origem_dm = "secoes" if (retomar and _existe(con, "secoes")) else "secoes_m"
    dm = con.execute(f"SELECT sum(CONTRIB_MARGEM) FROM {origem_dm}").fetchone()[0] or 0
    info["delta_margem_nacional"] = int(dm)
    # Participação de cada seção na mudança NACIONAL da margem
    _criar(con, "secoes", f"""
        SELECT *, CASE WHEN coalesce(APTOS_1, APTOS_2) IS NULL THEN NULL
                       ELSE ntile(5) OVER (ORDER BY coalesce(APTOS_1, APTOS_2), SG_UF, CD_MUNICIPIO, NR_ZONA, NR_SECAO) END AS QUINTIL_APTOS,
               CONTRIB_MARGEM / NULLIF({dm}, 0) * 100 AS PART_DM_NACIONAL_PCT
        FROM secoes_m ORDER BY SG_UF, CD_MUNICIPIO, NR_ZONA, NR_SECAO""", retomar)
    # Libera espaço do banco de trabalho (intermediárias já consumidas)
    for v in ("secoes_q2", "secoes_q", "secoes_flags", "secoes_enr"):
        con.execute(f"DROP VIEW IF EXISTS {v}")
    for t in ("secoes_m", "secoes_bruta"):
        con.execute(f"DROP TABLE IF EXISTS {t}")
    con.execute("CHECKPOINT")

    c.base.mkdir(parents=True, exist_ok=True)
    con.execute(f"COPY secoes TO '{c.secoes.as_posix()}' (FORMAT parquet, COMPRESSION zstd)")
    con.execute(f"COPY votaveis TO '{c.candidatos.as_posix()}' (FORMAT parquet)")
    info["n_secoes"] = con.execute("""SELECT STATUS_PAREAMENTO, count(*) n FROM secoes
                                      GROUP BY 1 ORDER BY 1""").df().set_index("STATUS_PAREAMENTO")["n"].to_dict()
    log.info("Base por seção: %s", info["n_secoes"])
    return info


def _views(con) -> set[str]:
    return {r[0] for r in con.execute(
        "SELECT view_name FROM duckdb_views() WHERE NOT internal").fetchall()}


def _preparar_locais(con, disponivel: bool) -> None:
    if disponivel:
        cols = _colunas(con, "stg_locais_votacao")
        g = lambda c, t="NULL": c if c in cols else t
        # Coordenada só vale como PAR, dentro do Brasil e sem o marcador -1 do TSE
        valida = (f"{g('NR_LATITUDE')} BETWEEN -34 AND 6 AND {g('NR_LONGITUDE')} BETWEEN -74 AND -28 "
                  f"AND {g('NR_LATITUDE')} <> -1 AND {g('NR_LONGITUDE')} <> -1")
        # Sem NR_TURNO no arquivo, o cadastro vale para os dois turnos
        origem = ("stg_locais_votacao" if "NR_TURNO" in cols else
                  "(SELECT *, T AS NR_TURNO FROM stg_locais_votacao CROSS JOIN (VALUES (1), (2)) v(T))")
        con.execute(f"""
            CREATE OR REPLACE TABLE locais_turno AS
            SELECT NR_TURNO, SG_UF, CD_MUNICIPIO, NR_ZONA, NR_SECAO,
                   any_value({g('NR_LOCAL_VOTACAO')}) AS NR_LOCAL_VOTACAO,
                   any_value({g('NM_LOCAL_VOTACAO')}) AS NM_LOCAL_VOTACAO,
                   any_value({g('DS_ENDERECO')}) AS DS_ENDERECO,
                   any_value(CASE WHEN {valida} THEN {g('NR_LATITUDE')} END) AS NR_LATITUDE,
                   any_value(CASE WHEN {valida} THEN {g('NR_LONGITUDE')} END) AS NR_LONGITUDE,
                   any_value({g('DS_TIPO_SECAO_AGREGADA')}) AS TIPO_SECAO,
                   any_value({g('NR_SECAO_PRINCIPAL')}) AS NR_SECAO_PRINCIPAL
            FROM {origem} GROUP BY ALL""")
    else:
        con.execute("""CREATE OR REPLACE TABLE locais_turno (NR_TURNO BIGINT, SG_UF VARCHAR,
            CD_MUNICIPIO BIGINT, NR_ZONA BIGINT, NR_SECAO BIGINT, NR_LOCAL_VOTACAO BIGINT,
            NM_LOCAL_VOTACAO VARCHAR, DS_ENDERECO VARCHAR, NR_LATITUDE DOUBLE, NR_LONGITUDE DOUBLE,
            TIPO_SECAO VARCHAR, NR_SECAO_PRINCIPAL BIGINT)""")


COLUNAS_TTE = ("QT_ELEITOR_TTE", "QT_ELEITORES_TTE", "QT_TTE", "QT_ELEITOR", "QT_ELEITORES")


def _preparar_tte(con, disponivel: bool) -> None:
    """Saldo de transferência temporária por seção e turno (só diagnóstico).

    Usa uma coluna de quantidade com nome conhecido e exige NR_TURNO; sem isso,
    a fonte é ignorada (registrado no log) em vez de adivinhar o significado."""
    cols = _colunas(con, "stg_tte_secao") if disponivel else []
    qt = next((c for c in COLUNAS_TTE if c in cols), None)
    if disponivel and qt and {"NR_SECAO", "NR_TURNO"} <= set(cols):
        con.execute(f"""
            CREATE OR REPLACE TABLE tte_secao AS
            SELECT SG_UF, CD_MUNICIPIO, NR_ZONA, NR_SECAO,
                   sum(CASE WHEN NR_TURNO = 1 THEN "{qt}" END) AS TTE_1,
                   sum(CASE WHEN NR_TURNO = 2 THEN "{qt}" END) AS TTE_2
            FROM stg_tte_secao GROUP BY ALL""")
    else:
        if disponivel:
            log.warning("Arquivo de TTE ignorado: precisa de NR_TURNO, NR_SECAO e uma de %s. Colunas: %s",
                        COLUNAS_TTE, cols)
        con.execute("""CREATE OR REPLACE TABLE tte_secao (SG_UF VARCHAR, CD_MUNICIPIO BIGINT,
            NR_ZONA BIGINT, NR_SECAO BIGINT, TTE_1 BIGINT, TTE_2 BIGINT)""")


# ===========================================================================
# 3. Métricas (mesmas expressões para seção e para qualquer agregação)
# ===========================================================================
def _pct(num: str, den: str) -> str:
    return f"(({num}) * 100.0 / NULLIF({den}, 0))"


def sql_metricas(eliminados: list[int]) -> str:
    """Expressões SQL das métricas. Pressupõe colunas absolutas X_1 / X_2."""
    e = []
    for x in ["LULA", "FLAVIO", "BRANCOS", "NULOS", "NULOS_TEC", "ANULADOS", "APTOS", "COMPARECIMENTO",
              "ABSTENCOES", "VOTOS_TOTAL"]:
        e.append(f"{x}_2 - {x}_1 AS D_{x}")
    e += [
        "LULA_1 + FLAVIO_1 + OUTROS_1 AS VALIDOS_1",
        "LULA_2 + FLAVIO_2 + coalesce(OUTROS_2, 0) AS VALIDOS_2",
        "(LULA_2 + FLAVIO_2 + coalesce(OUTROS_2, 0)) - (LULA_1 + FLAVIO_1 + OUTROS_1) AS D_VALIDOS",
        "(BRANCOS_2 + NULOS_2 + coalesce(NULOS_TEC_2, 0) + ANULADOS_2) - (BRANCOS_1 + NULOS_1 + coalesce(NULOS_TEC_1, 0) + ANULADOS_1) AS D_INVALIDOS",
        "(LULA_2 - FLAVIO_2) AS MARGEM_VOTOS_2", "(LULA_1 - FLAVIO_1) AS MARGEM_VOTOS_1",
        "(LULA_2 - FLAVIO_2) - (LULA_1 - FLAVIO_1) AS D_MARGEM_VOTOS",
        # Contribuição contábil: turno ausente conta como 0 (soma = mudança nacional exata)
        "(coalesce(LULA_2, 0) - coalesce(FLAVIO_2, 0)) - (coalesce(LULA_1, 0) - coalesce(FLAVIO_1, 0)) AS CONTRIB_MARGEM",
        _pct("LULA_2 - LULA_1", "LULA_1") + " AS CRESC_LULA_PCT",
        _pct("FLAVIO_2 - FLAVIO_1", "FLAVIO_1") + " AS CRESC_FLAVIO_PCT",
    ]
    for t in (1, 2):
        val = f"(LULA_{t} + FLAVIO_{t} + coalesce(OUTROS_{t}, 0))"
        comp = f"coalesce(COMPARECIMENTO_{t}, VOTOS_TOTAL_{t})"
        for x in ("LULA", "FLAVIO"):
            e += [_pct(f"{x}_{t}", f"APTOS_{t}") + f" AS PA_{x}_{t}",
                  _pct(f"{x}_{t}", comp) + f" AS PC_{x}_{t}",
                  _pct(f"{x}_{t}", val) + f" AS PV_{x}_{t}"]
        e += [_pct(f"ABSTENCOES_{t}", f"APTOS_{t}") + f" AS PA_ABST_{t}",
              _pct(f"{comp}", f"APTOS_{t}") + f" AS PA_COMPARECIMENTO_{t}",
              _pct(f"BRANCOS_{t}", comp) + f" AS PC_BRANCOS_{t}",
              _pct(f"NULOS_{t}", comp) + f" AS PC_NULOS_{t}",
              _pct(f"BRANCOS_{t} + NULOS_{t} + coalesce(NULOS_TEC_{t}, 0) + ANULADOS_{t}", comp) + f" AS PC_INVALIDOS_{t}"]
    e += [_pct("OUTROS_1", "APTOS_1") + " AS PA_OUTROS_1",
          _pct("OUTROS_1", "(LULA_1 + FLAVIO_1 + OUTROS_1)") + " AS PV_OUTROS_1"]
    for nr in eliminados:
        e.append(_pct(f"C{nr}_1", "APTOS_1") + f" AS PA_C{nr}_1")
        e.append(_pct(f"C{nr}_1", "(LULA_1 + FLAVIO_1 + OUTROS_1)") + f" AS PV_C{nr}_1")
    # Diferenças em pontos percentuais (cada denominador explícito)
    for d in ("PA", "PC", "PV"):
        for x in ("LULA", "FLAVIO"):
            e.append(f"{_pct(f'{x}_2', _den(d, 2))} - {_pct(f'{x}_1', _den(d, 1))} AS D{d}_{x}")
        e.append(f"({_pct('LULA_2 - FLAVIO_2', _den(d, 2))}) - ({_pct('LULA_1 - FLAVIO_1', _den(d, 1))}) "
                 f"AS D{d}_MARGEM")
    e += [f"{_pct('ABSTENCOES_2', 'APTOS_2')} - {_pct('ABSTENCOES_1', 'APTOS_1')} AS DPA_ABST",
          f"{_pct('BRANCOS_2', _den('PC', 2))} - {_pct('BRANCOS_1', _den('PC', 1))} AS DPC_BRANCOS",
          f"{_pct('NULOS_2', _den('PC', 2))} - {_pct('NULOS_1', _den('PC', 1))} AS DPC_NULOS",
          f"{_pct('BRANCOS_2 + NULOS_2 + coalesce(NULOS_TEC_2, 0) + ANULADOS_2', _den('PC', 2))} - "
          f"{_pct('BRANCOS_1 + NULOS_1 + coalesce(NULOS_TEC_1, 0) + ANULADOS_1', _den('PC', 1))} AS DPC_INVALIDOS"]
    lider = lambda t: (f"CASE WHEN LULA_{t} IS NULL THEN NULL WHEN LULA_{t} > FLAVIO_{t} THEN 'Lula' "
                       f"WHEN FLAVIO_{t} > LULA_{t} THEN 'Flávio' ELSE 'Empate' END")
    e += [f"{lider(1)} AS LIDER_1", f"{lider(2)} AS LIDER_2",
          f"""CASE WHEN LULA_1 IS NULL OR LULA_2 IS NULL THEN NULL
                   WHEN ({lider(1)}) = ({lider(2)}) THEN 'Mantida'
                   ELSE ({lider(1)}) || ' → ' || ({lider(2)}) END AS INVERSAO"""]
    return ",\n  ".join(e)


def _den(prefixo: str, t: int) -> str:
    return {"PA": f"APTOS_{t}", "PC": f"coalesce(COMPARECIMENTO_{t}, VOTOS_TOTAL_{t})",
            "PV": f"(LULA_{t} + FLAVIO_{t} + coalesce(OUTROS_{t}, 0))"}[prefixo]


# ===========================================================================
# 3.2 Agregações derivadas da base por seção
# ===========================================================================
NIVEIS = {
    "brasil": [],
    "uf": ["SG_UF"],
    "municipio": ["SG_UF", "CD_MUNICIPIO"],
    "zona": ["SG_UF", "CD_MUNICIPIO", "NR_ZONA"],
    "local": ["SG_UF", "CD_MUNICIPIO", "NR_ZONA", "NR_LOCAL_VOTACAO"],
}


def agregar(con, c: cfg.Caminhos, eliminados: list[int]) -> dict[str, int]:
    """Grava agregado_<nivel>.parquet. Somas incluem TODAS as seções de cada turno."""
    somas = []
    for t in (1, 2):
        for x in COLS_ABS:
            somas.append(f"sum({x}_{t}) AS {x}_{t}")
    somas += [f"sum(C{nr}_1) AS C{nr}_1" for nr in eliminados]
    contagens = """
        count(*) AS N_SECOES,
        count(*) FILTER (WHERE coalesce(TEM_VOTOS_1, false) OR coalesce(TEM_DETALHE_1, false)) AS N_SECOES_1T,
        count(*) FILTER (WHERE coalesce(TEM_VOTOS_2, false) OR coalesce(TEM_DETALHE_2, false)) AS N_SECOES_2T,
        count(*) FILTER (WHERE F_SEM_DETALHE) AS N_SEM_DETALHE,
        count(*) FILTER (WHERE STATUS_PAREAMENTO = 'PAREADA') AS N_PAREADAS,
        count(*) FILTER (WHERE STATUS_PAREAMENTO = 'SO_1T') AS N_SO_1T,
        count(*) FILTER (WHERE STATUS_PAREAMENTO = 'SO_2T') AS N_SO_2T,
        count(*) FILTER (WHERE COMPARAVEL) AS N_COMPARAVEIS,
        count(*) FILTER (WHERE INVERSAO = 'Flávio → Lula') AS N_INV_FLAVIO_LULA,
        count(*) FILTER (WHERE INVERSAO = 'Lula → Flávio') AS N_INV_LULA_FLAVIO,
        count(*) FILTER (WHERE INVERSAO LIKE '%→%') AS N_INVERSOES,
        count(*) FILTER (WHERE D_LULA > 0) AS N_LULA_CRESCEU, count(*) FILTER (WHERE D_LULA < 0) AS N_LULA_CAIU,
        count(*) FILTER (WHERE D_FLAVIO > 0) AS N_FLAVIO_CRESCEU, count(*) FILTER (WHERE D_FLAVIO < 0) AS N_FLAVIO_CAIU,
        sum(CONTRIB_MARGEM) AS CONTRIB_MARGEM,
        sum(CONTRIB_MARGEM) FILTER (WHERE STATUS_PAREAMENTO = 'PAREADA') AS CONTRIB_MARGEM_PAREADAS,
        count(*) FILTER (WHERE F_ELEITORADO_ALTERADO) AS N_ELEITORADO_ALTERADO"""
    # As métricas do agregado usam OUTROS_2 (normalmente 0)
    metr = sql_metricas(eliminados)
    dm = con.execute("SELECT sum(CONTRIB_MARGEM) FROM secoes").fetchone()[0] or 0
    n = {}
    for nivel, chaves in NIVEIS.items():
        grp = ", ".join(chaves)
        extra = ""
        if nivel in ("municipio", "zona", "local"):
            extra = ", any_value(NM_MUNICIPIO) AS NM_MUNICIPIO"
        if nivel == "local":
            extra += (", any_value(NM_LOCAL_VOTACAO) AS NM_LOCAL_VOTACAO, any_value(DS_ENDERECO) AS DS_ENDERECO,"
                      " any_value(LAT_LOCAL) AS LAT_LOCAL, any_value(LON_LOCAL) AS LON_LOCAL")
        con.execute(f"""
            CREATE OR REPLACE TABLE agg AS
            SELECT {grp + "," if grp else ""} {", ".join(somas)}, {contagens} {extra}
            FROM secoes {"GROUP BY " + grp if grp else ""}""")
        con.execute(f"""CREATE OR REPLACE TABLE agg2 AS SELECT *, {metr},
                        CONTRIB_MARGEM / NULLIF({dm}, 0) * 100 AS PART_DM_NACIONAL_PCT FROM agg""")
        con.execute(f"COPY agg2 TO '{c.agregado(nivel).as_posix()}' (FORMAT parquet)")
        n[nivel] = con.execute("SELECT count(*) FROM agg2").fetchone()[0]
    log.info("Agregações gravadas: %s", n)
    return n


def classificar_porte(aptos: pd.Series) -> pd.Series:
    bordas = [f[0] for f in cfg.FAIXAS_PORTE] + [cfg.FAIXAS_PORTE[-1][1]]
    return pd.cut(aptos, bins=bordas, labels=[f[2] for f in cfg.FAIXAS_PORTE], right=False)
