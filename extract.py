"""
extract.py — ETAPA 1: EXTRAÇÃO E AUDITORIA DE ESQUEMA

Fase 2 (mudanças em relação à versão anterior):
  - NÃO pré-agrega mais os chunks. A pré-agregação escondia registros
    duplicados; agora as linhas brutas (já filtradas para Presidente) vão para
    um Parquet de "staging", onde a auditoria conta duplicidades e a base é
    montada com DuckDB.
  - Não presume esquema: lê o cabeçalho real de cada CSV, registra colunas,
    tipos, códigos e valores especiais, e falha com mensagem clara se faltar um
    campo obrigatório (aceitando nomes alternativos definidos aqui).
  - Cada linha de staging guarda arquivo, membro do ZIP e número da linha no
    CSV original, para rastrear qualquer número do painel até a fonte.
"""

from __future__ import annotations

import logging
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import requests

import config as cfg

log = logging.getLogger(__name__)


class ErroEsquema(RuntimeError):
    """Arquivo do TSE sem um campo obrigatório (nem sob nomes alternativos)."""


# ===========================================================================
# Campos lógicos por fonte: nome padronizado -> nomes aceitos no arquivo.
# obrig=True: sem ele a fonte não pode ser usada.
# Além destes, TODAS as colunas QT_* presentes são preservadas.
# ===========================================================================
_CHAVES = {
    "NR_TURNO": (["NR_TURNO"], True),
    "SG_UF": (["SG_UF"], True),
    "CD_MUNICIPIO": (["CD_MUNICIPIO"], True),
    "NM_MUNICIPIO": (["NM_MUNICIPIO"], False),
    "NR_ZONA": (["NR_ZONA"], True),
}
_SECAO = {"NR_SECAO": (["NR_SECAO"], True)}
_CARGO = {"CD_CARGO": (["CD_CARGO"], False), "DS_CARGO": (["DS_CARGO"], False)}
_GERACAO = {"DT_GERACAO": (["DT_GERACAO"], False), "HH_GERACAO": (["HH_GERACAO"], False)}

CAMPOS = {
    "votacao_secao": {**_CHAVES, **_SECAO, **_CARGO, **_GERACAO,
                      "NR_VOTAVEL": (["NR_VOTAVEL"], True),
                      "NM_VOTAVEL": (["NM_VOTAVEL"], True),
                      "QT_VOTOS": (["QT_VOTOS"], True),
                      "SQ_CANDIDATO": (["SQ_CANDIDATO"], False),
                      "NR_LOCAL_VOTACAO": (["NR_LOCAL_VOTACAO"], False),
                      "NM_LOCAL_VOTACAO": (["NM_LOCAL_VOTACAO"], False),
                      "DS_ENDERECO": (["DS_LOCAL_VOTACAO_ENDERECO", "DS_ENDERECO"], False)},
    "detalhe_secao": {**_CHAVES, **_SECAO, **_CARGO, **_GERACAO,
                      "ST_VOTO_EM_TRANSITO": (["ST_VOTO_EM_TRANSITO"], False),
                      "NR_LOCAL_VOTACAO": (["NR_LOCAL_VOTACAO"], False)},
    "votacao_munzona": {**_CHAVES, **_CARGO, **_GERACAO,
                        "NR_CANDIDATO": (["NR_CANDIDATO", "NR_VOTAVEL"], True),
                        "NM_CANDIDATO": (["NM_URNA_CANDIDATO", "NM_CANDIDATO", "NM_VOTAVEL"], False)},
    "detalhe_munzona": {**_CHAVES, **_CARGO, **_GERACAO},
    "locais_votacao": {**_CHAVES, **_SECAO,
                       "NR_TURNO": (["NR_TURNO"], False),
                       "NR_LOCAL_VOTACAO": (["NR_LOCAL_VOTACAO"], False),
                       "NM_LOCAL_VOTACAO": (["NM_LOCAL_VOTACAO"], False),
                       "DS_ENDERECO": (["DS_ENDERECO"], False),
                       "NM_BAIRRO": (["NM_BAIRRO"], False),
                       "NR_LATITUDE": (["NR_LATITUDE"], False),
                       "NR_LONGITUDE": (["NR_LONGITUDE"], False),
                       "NR_SECAO_PRINCIPAL": (["NR_SECAO_PRINCIPAL"], False),
                       "DS_TIPO_SECAO_AGREGADA": (["DS_TIPO_SECAO_AGREGADA"], False)},
    # Layout real: chaves de ORIGEM e DESTINO; usamos a seção de destino (onde o eleitor vota)
    "tte_secao": {"NR_TURNO": (["NR_TURNO"], True), "SG_UF": (["SG_UF", "SG_UF_DESTINO"], True),
                  "CD_MUNICIPIO": (["CD_MUNICIPIO", "CD_MUNICIPIO_DESTINO"], True),
                  "NR_ZONA": (["NR_ZONA", "NR_ZONA_DESTINO"], True),
                  "NR_SECAO": (["NR_SECAO", "NR_SECAO_DESTINO"], True)},
}

# Filtro de cargo por fonte (as de detalhe e munzona trazem todos os cargos)
FILTRA_CARGO = {"votacao_secao", "detalhe_secao", "votacao_munzona", "detalhe_munzona"}

COLS_FLOAT = {"NR_LATITUDE", "NR_LONGITUDE"}
# Campos que não podem ficar vazios
CAMPOS_CRITICOS = {"NR_TURNO", "CD_MUNICIPIO", "NR_ZONA", "NR_SECAO", "NR_VOTAVEL", "NR_CANDIDATO", "CD_CARGO"}


def _eh_numerica(col: str) -> bool:
    return col.startswith(("QT_", "NR_", "CD_", "SQ_")) and col not in COLS_FLOAT


# ===========================================================================
# 1.1 Download (cache + .part + checagem de tamanho)
# ===========================================================================
def baixar_arquivo(url: str, destino: Path, forcar: bool = False) -> Path:
    """Baixa `url` em streaming. Reaproveita o cache se o tamanho local for
    igual ao Content-Length do servidor. Grava em .part e só renomeia no fim."""
    destino = Path(destino)
    tamanho_remoto = None
    try:
        head = requests.head(url, allow_redirects=True, timeout=30)
        head.raise_for_status()
        tamanho_remoto = int(head.headers.get("Content-Length", 0)) or None
        log.info("Servidor: %s | Last-Modified: %s | %.1f MB", url.rsplit("/", 1)[-1],
                 head.headers.get("Last-Modified", "?"), (tamanho_remoto or 0) / 1e6)
    except requests.RequestException as exc:
        log.warning("HEAD falhou (%s). Seguindo com GET.", exc)

    if destino.exists() and not forcar:
        if tamanho_remoto is None or destino.stat().st_size == tamanho_remoto:
            log.info("Usando cache local: %s", destino.name)
            return destino
        log.info("Arquivo local difere do remoto (versão nova do TSE?). Baixando de novo.")

    parcial = destino.with_suffix(destino.suffix + ".part")
    try:
        from tqdm import tqdm
    except ImportError:
        tqdm = None
    with requests.get(url, stream=True, timeout=60) as resp:
        resp.raise_for_status()
        total = int(resp.headers.get("Content-Length", 0)) or None
        barra = tqdm(total=total, unit="B", unit_scale=True, desc=destino.name) if tqdm else None
        with open(parcial, "wb") as fh:
            for bloco in resp.iter_content(chunk_size=1 << 20):
                fh.write(bloco)
                if barra:
                    barra.update(len(bloco))
        if barra:
            barra.close()
    parcial.replace(destino)
    log.info("Download concluído: %s (%.1f MB)", destino.name, destino.stat().st_size / 1e6)
    return destino


# ===========================================================================
# 1.2 Seleção de membros do ZIP
# ===========================================================================
class Origem:
    """Fonte de CSVs: um ZIP do TSE **ou** a pasta que o macOS cria ao
    descompactar o ZIP automaticamente (mesmos CSVs dentro)."""

    def __init__(self, caminho: Path):
        self.caminho = Path(caminho)
        self.nome = self.caminho.name
        self._zf = None

    def __enter__(self):
        if self.caminho.is_file():
            self._zf = zipfile.ZipFile(self.caminho)
        return self

    def __exit__(self, *exc):
        if self._zf:
            self._zf.close()

    def nomes(self) -> list[str]:
        if self._zf:
            return self._zf.namelist()
        return sorted(p.name for p in self.caminho.iterdir() if p.is_file())

    def abrir(self, nome: str):
        return self._zf.open(nome) if self._zf else open(self.caminho / nome, "rb")


def membros_csv(origem: "Origem | zipfile.ZipFile") -> tuple[list[str], list[str]]:
    """(lidos, todos) — escolhe UM conjunto de CSVs, para nunca contar em dobro.

    O TSE às vezes publica, no mesmo pacote, um CSV por UF, um "_BR" (só a
    abrangência nacional, ex.: Presidente) e um "_BRASIL" (todas as UFs juntas).
    Ordem de preferência: _BR  >  _BRASIL  >  todos os CSVs por UF.
    """
    nomes = origem.nomes() if isinstance(origem, Origem) else origem.namelist()
    todos = [n for n in nomes if n.lower().endswith((".csv", ".txt"))
             and not Path(n).name.lower().startswith("leiame")]
    if not todos:
        raise ErroEsquema(f"Nenhum CSV em {getattr(origem, 'nome', getattr(origem, 'filename', '?'))}")
    br = [n for n in todos if Path(n).stem.upper().endswith("_BR")]
    brasil = [n for n in todos if Path(n).stem.upper().endswith("_BRASIL")]
    return (br or brasil or todos), todos


def _resolver_colunas(fonte: str, cabecalho: list[str]) -> tuple[dict, list[str]]:
    """Mapeia nome padronizado -> nome real; devolve também os ausentes obrigatórios."""
    mapa, faltando = {}, []
    for padrao, (alternativas, obrig) in CAMPOS[fonte].items():
        achado = next((a for a in alternativas if a in cabecalho), None)
        if achado:
            mapa[padrao] = achado
        elif obrig:
            faltando.append(f"{padrao} (aceitos: {', '.join(alternativas)})")
    for c in cabecalho:  # todas as quantidades
        if c.startswith("QT_") and c not in mapa.values():
            mapa[c] = c
    return mapa, faltando


# ===========================================================================
# 1.3 Staging: CSV (dentro do ZIP) -> Parquet, com auditoria
# ===========================================================================
def preparar_staging(fonte: str, zip_path: Path, destino: Path,
                     chunksize: int | None = None) -> dict:
    """Lê a fonte em chunks, filtra Presidente, converte tipos com contagem de
    falhas e grava Parquet. Devolve o dicionário de auditoria da fonte."""
    chunksize = chunksize or cfg.CHUNKSIZE
    aud = {"fonte": fonte, "arquivo": Path(zip_path).name,
           "tamanho_mb": round((Path(zip_path).stat().st_size if Path(zip_path).is_file() else
                                sum(p.stat().st_size for p in Path(zip_path).iterdir())) / 1e6, 2),
           "membros_todos": [], "membros_lidos": [], "colunas_por_membro": {},
           "colunas_ignoradas": [], "linhas_lidas": 0, "linhas_staging": 0,
           "turnos": {}, "cargos": {}, "geracao": {}, "falhas_numericas": {},
           "valores_negativos": {}, "exemplos_falhas": {}, "demo": False}

    with Origem(zip_path) as zf:
        lidos, todos = membros_csv(zf)
        aud["membros_todos"], aud["membros_lidos"] = todos, lidos

        # Passo 1: cabeçalhos de todos os membros -> conjunto final de colunas
        mapas = {}
        for m in lidos:
            with zf.abrir(m) as fh:
                cab = pd.read_csv(fh, nrows=0, **cfg.TSE_CSV_KWARGS).columns.tolist()
            mapa, faltando = _resolver_colunas(fonte, cab)
            if faltando:
                raise ErroEsquema(f"{fonte}/{m}: campos obrigatórios ausentes: {'; '.join(faltando)}. "
                                  f"Colunas encontradas: {', '.join(cab)}")
            mapas[m] = mapa
            aud["colunas_por_membro"][m] = cab
            aud["colunas_ignoradas"] = sorted(set(aud["colunas_ignoradas"]) |
                                              (set(cab) - set(mapa.values())))
        colunas_finais = sorted(set().union(*[set(mp) for mp in mapas.values()]))
        schema = pa.schema(
            [(c, pa.float64() if c in COLS_FLOAT else pa.int64() if _eh_numerica(c) else pa.string())
             for c in colunas_finais]
            + [("__ARQUIVO", pa.string()), ("__MEMBRO", pa.string()), ("__LINHA", pa.int64())])

        turnos, cargos, geracao = Counter(), Counter(), Counter()
        falhas, negativos, exemplos = Counter(), Counter(), defaultdict(list)
        destino.parent.mkdir(parents=True, exist_ok=True)
        escritor = pq.ParquetWriter(destino, schema, compression="zstd")
        try:
            for m in lidos:
                mapa = mapas[m]
                inverso = {real: padrao for padrao, real in mapa.items()}
                with zf.abrir(m) as fh:
                    leitor = pd.read_csv(fh, usecols=list(inverso), dtype=str, keep_default_na=False,
                                         chunksize=chunksize, **cfg.TSE_CSV_KWARGS)
                    inicio = 2  # linha 1 = cabeçalho
                    for chunk in leitor:
                        n = len(chunk)
                        aud["linhas_lidas"] += n
                        chunk = chunk.rename(columns=inverso)
                        chunk["__LINHA"] = np.arange(inicio, inicio + n, dtype="int64")
                        inicio += n

                        if "CD_CARGO" in chunk:
                            cargos.update(chunk["CD_CARGO"].value_counts().to_dict())
                        if "DT_GERACAO" in chunk:
                            geracao.update((chunk["DT_GERACAO"] + " " + chunk.get("HH_GERACAO", "")).value_counts().to_dict())
                            if chunk["DT_GERACAO"].str.contains(cfg.MARCADOR_DEMO, regex=False).any():
                                aud["demo"] = True

                        if fonte in FILTRA_CARGO:
                            if "CD_CARGO" in chunk:
                                chunk = chunk[pd.to_numeric(chunk["CD_CARGO"].str.strip(), errors="coerce")
                                              == cfg.CD_CARGO_PRESIDENTE]
                            elif "DS_CARGO" in chunk:
                                chunk = chunk[chunk["DS_CARGO"].str.upper().str.strip() == "PRESIDENTE"]
                            else:  # sem como filtrar: somaria todos os cargos
                                raise ErroEsquema(f"{fonte}/{m}: sem CD_CARGO nem DS_CARGO — impossível "
                                                  "isolar o cargo de Presidente.")

                        # Conversão de tipos com contagem de falhas (sem presumir)
                        for c in chunk.columns:
                            if c == "__LINHA":
                                continue
                            bruto = chunk[c].str.strip()
                            if c in COLS_FLOAT:
                                conv = pd.to_numeric(bruto.str.replace(",", ".", regex=False), errors="coerce")
                            elif _eh_numerica(c):
                                conv = pd.to_numeric(bruto, errors="coerce")
                            else:
                                continue
                            # Vazio em chave ou quantidade também é falha (sumiria das somas)
                            critica = c in CAMPOS_CRITICOS or c.startswith("QT_")
                            ruim = conv.isna() & (bruto.ne("") | critica)
                            if ruim.any():
                                falhas[c] += int(ruim.sum())
                                if len(exemplos[c]) < 5:
                                    exemplos[c].extend(bruto[ruim].unique()[:5 - len(exemplos[c])].tolist())
                            if c.startswith("QT_"):
                                negativos[c] += int((conv < 0).sum())
                            chunk[c] = conv.astype("Float64") if c in COLS_FLOAT else conv.astype("Int64")
                        if "NR_TURNO" in chunk:
                            turnos.update(chunk["NR_TURNO"].value_counts().to_dict())

                        chunk["__ARQUIVO"] = Path(zip_path).name
                        chunk["__MEMBRO"] = m
                        chunk = chunk.reindex(columns=schema.names)
                        escritor.write_table(pa.Table.from_pandas(chunk, schema=schema, preserve_index=False))
                        aud["linhas_staging"] += len(chunk)
                        log.info("  %s/%s: %s linhas lidas", fonte, Path(m).name,
                                 f"{aud['linhas_lidas']:,}".replace(",", "."))
        finally:
            escritor.close()

    aud["turnos"] = {int(k): int(v) for k, v in turnos.items()}
    aud["cargos"] = {str(k): int(v) for k, v in cargos.most_common(20)}
    aud["geracao"] = dict(geracao.most_common(5))
    aud["falhas_numericas"] = dict(falhas)
    aud["valores_negativos"] = {k: v for k, v in negativos.items() if v}
    aud["exemplos_falhas"] = {k: v for k, v in exemplos.items()}
    aud["colunas_staging"] = schema.names
    log.info("%s: %s linhas lidas -> %s em staging | turnos %s", fonte,
             f"{aud['linhas_lidas']:,}".replace(",", "."),
             f"{aud['linhas_staging']:,}".replace(",", "."), aud["turnos"])
    return aud


def eh_arquivo_demo(zip_path: Path) -> bool:
    return cfg.MARCADOR_DEMO in Path(zip_path).name.upper()

