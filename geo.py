"""
geo.py — ETAPA 4: GEOLOCALIZAÇÃO

  1. De-para código de município TSE -> código IBGE (7 dígitos).
     O TSE usa uma numeração própria (ex.: São Paulo = 71072 no TSE, 3550308 no
     IBGE). Sem esse de-para, o join com qualquer GeoJSON oficial falha.
     Fallback: casamento por nome normalizado + UF via API de localidades do IBGE
     (cobre municípios criados depois da última atualização da tabela).
  2. Malha municipal oficial do IBGE (GeoJSON), com cache local.
  3. Centroides de cada município (para o mapa de calor de densidade).
"""

from __future__ import annotations

import json
import logging
import unicodedata

import numpy as np
import pandas as pd
import requests

import config as cfg

log = logging.getLogger(__name__)

URL_LOCALIDADES_IBGE = "https://servicodados.ibge.gov.br/api/v1/localidades/municipios"


def _normalizar(nome: str) -> str:
    """'São João d'Aliança' -> 'SAO JOAO DALIANCA' (para casar nomes TSE x IBGE)."""
    s = unicodedata.normalize("NFKD", str(nome)).encode("ascii", "ignore").decode()
    return "".join(ch for ch in s.upper() if ch.isalnum() or ch == " ").replace("  ", " ").strip()


# ===========================================================================
# 4.1 De-para TSE -> IBGE
# ===========================================================================
def carregar_depara() -> pd.DataFrame:
    """Tabela [CD_MUNICIPIO (TSE), CD_IBGE] com cache em data/raw/."""
    cache = cfg.DEPARA_FILE
    if not cache.exists():
        log.info("Baixando de-para TSE->IBGE...")
        resp = requests.get(cfg.URL_DEPARA_TSE_IBGE, timeout=60)
        resp.raise_for_status()
        cache.write_bytes(resp.content)
    dp = pd.read_csv(cache, dtype={"codigo_tse": "int32", "codigo_ibge": "string"})
    return dp.rename(columns={"codigo_tse": "CD_MUNICIPIO", "codigo_ibge": "CD_IBGE"})[
        ["CD_MUNICIPIO", "CD_IBGE"]]


def _localidades_ibge() -> pd.DataFrame:
    """Lista oficial de municípios do IBGE (id, nome, UF) — usada no fallback."""
    cache = cfg.LOCALIDADES_IBGE_FILE
    if not cache.exists():
        resp = requests.get(URL_LOCALIDADES_IBGE, timeout=60)
        resp.raise_for_status()
        cache.write_bytes(resp.content)
    dados = json.loads(cache.read_text(encoding="utf-8"))
    linhas = []
    for m in dados:
        try:  # estrutura: municipio -> microrregiao -> mesorregiao -> UF -> sigla
            uf = m["microrregiao"]["mesorregiao"]["UF"]["sigla"]
        except (KeyError, TypeError):
            uf = (m.get("regiao-imediata") or {}).get("regiao-intermediaria", {}).get("UF", {}).get("sigla")
        linhas.append({"CD_IBGE": str(m["id"]), "SG_UF": uf, "NOME_NORM": _normalizar(m["nome"])})
    return pd.DataFrame(linhas)


def anexar_codigo_ibge(mun: pd.DataFrame) -> pd.DataFrame:
    """Adiciona CD_IBGE ao dataframe municipal (de-para + fallback por nome)."""
    mun = mun.merge(carregar_depara(), on="CD_MUNICIPIO", how="left")

    faltando = mun["CD_IBGE"].isna() & ~mun["SG_UF"].isin(cfg.UFS_EXCLUIR_MAPA)
    if faltando.any():
        log.info("%d municípios sem código IBGE no de-para; tentando por nome+UF...", faltando.sum())
        try:
            loc = _localidades_ibge()
            aux = mun.loc[faltando, ["SG_UF", "NM_MUNICIPIO"]].copy()
            aux["NOME_NORM"] = aux["NM_MUNICIPIO"].map(_normalizar)
            aux = aux.reset_index().merge(loc, on=["SG_UF", "NOME_NORM"], how="left").set_index("index")
            mun.loc[aux.index, "CD_IBGE"] = aux["CD_IBGE"]
        except requests.RequestException as exc:
            log.warning("Fallback por nome indisponível (%s)", exc)

    ainda = mun["CD_IBGE"].isna() & ~mun["SG_UF"].isin(cfg.UFS_EXCLUIR_MAPA)
    if ainda.any():
        log.warning("Sem código IBGE (ficarão fora do mapa): %s",
                    ", ".join(mun.loc[ainda, "NM_MUNICIPIO"].astype(str) + "/" +
                              mun.loc[ainda, "SG_UF"].astype(str)))
    return mun


# ===========================================================================
# 4.2 Malha municipal (GeoJSON)
# ===========================================================================
def carregar_geojson() -> dict:
    """GeoJSON dos municípios com feature['id'] = código IBGE (string 7 dígitos)."""
    if cfg.GEOJSON_FILE.exists():
        return json.loads(cfg.GEOJSON_FILE.read_text(encoding="utf-8"))

    ultimo_erro = None
    for url in cfg.URLS_GEOJSON_IBGE:
        try:
            log.info("Baixando malha municipal do IBGE: %s", url.split("?")[0])
            resp = requests.get(url, timeout=180)
            resp.raise_for_status()
            gj = resp.json()
            break
        except (requests.RequestException, ValueError) as exc:
            ultimo_erro = exc
            log.warning("Falhou (%s), tentando próxima URL...", exc)
    else:
        raise RuntimeError(f"Não foi possível baixar a malha do IBGE: {ultimo_erro}")

    # Padroniza o identificador de cada feição (a API do IBGE usa 'codarea')
    for feat in gj["features"]:
        props = feat.get("properties") or {}
        cod = props.get("codarea") or props.get("CD_MUN") or props.get("id") or feat.get("id")
        feat["id"] = str(cod)
        feat["properties"] = {"CD_IBGE": str(cod)}  # descarta o resto: arquivo mais leve
        feat["geometry"] = _simplificar(feat["geometry"], cfg.GEOJSON_CASAS_DECIMAIS)

    cfg.GEOJSON_FILE.write_text(json.dumps(gj, separators=(",", ":")), encoding="utf-8")
    log.info("Malha salva: %d municípios (%.1f MB)", len(gj["features"]),
             cfg.GEOJSON_FILE.stat().st_size / 1e6)
    return gj


def _simplificar(geom: dict, casas: int) -> dict:
    """Arredonda coordenadas e remove vértices repetidos em sequência."""
    def anel(pts):
        saida = []
        for x, y in pts:
            p = [round(x, casas), round(y, casas)]
            if not saida or p != saida[-1]:
                saida.append(p)
        if len(saida) < 4:  # anel degenerado: mantém o original
            return [[round(x, casas), round(y, casas)] for x, y in pts]
        if saida[0] != saida[-1]:
            saida.append(saida[0])
        return saida

    if geom["type"] == "Polygon":
        geom["coordinates"] = [anel(r) for r in geom["coordinates"]]
    elif geom["type"] == "MultiPolygon":
        geom["coordinates"] = [[anel(r) for r in poly] for poly in geom["coordinates"]]
    return geom


# ===========================================================================
# 4.3 Centroides (para o mapa de calor de densidade)
# ===========================================================================
def _centroide_anel(anel: list) -> tuple[float, float, float]:
    """Centroide e área (fórmula do laço / shoelace) de um anel de polígono."""
    xy = np.asarray(anel, dtype=float)
    x, y = xy[:, 0], xy[:, 1]
    cruz = x[:-1] * y[1:] - x[1:] * y[:-1]
    area = cruz.sum() / 2
    if abs(area) < 1e-12:
        return float(x.mean()), float(y.mean()), 0.0
    cx = ((x[:-1] + x[1:]) * cruz).sum() / (6 * area)
    cy = ((y[:-1] + y[1:]) * cruz).sum() / (6 * area)
    return float(cx), float(cy), abs(area)


def centroides(geojson: dict) -> pd.DataFrame:
    """[CD_IBGE, LON, LAT] usando o maior polígono de cada município."""
    linhas = []
    for feat in geojson["features"]:
        geom = feat["geometry"]
        poligonos = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
        melhor = max((_centroide_anel(p[0]) for p in poligonos), key=lambda t: t[2])
        linhas.append({"CD_IBGE": feat["id"], "LON": melhor[0], "LAT": melhor[1]})
    return pd.DataFrame(linhas)
