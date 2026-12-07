"""
gerar_dados_demo.py — Gera ZIPs SINTÉTICOS no layout dos arquivos do TSE.

Uso exclusivo para TESTE do pipeline e do painel. Os números são aleatórios,
não representam o resultado da eleição, e ficam isolados em data/demo/.
Todos os CSVs levam o marcador "DEMO" em DT_GERACAO, e todos os ZIPs começam
com "DEMO_": o pipeline em modo real recusa esses arquivos.

Para exercitar a auditoria, o gerador inclui de propósito casos que existem
nos dados reais:
  - seções agregadas no 2º turno (somem do arquivo de votação do 2T);
  - seção nova só no 2º turno;
  - transferência temporária (aptos diferentes entre turnos);
  - votos anulados e apurados em separado (código 97);
  - outros cargos no arquivo de detalhe (filtro CD_CARGO == 1);
  - uma linha EXATAMENTE duplicada no detalhe (deve ser detectada e removida);
  - seções no exterior (UF = ZZ).

Uso:
    python gerar_dados_demo.py                # ~5% das seções reais
    python gerar_dados_demo.py --escala 0.2
    python pipeline.py --modo demo --usar-zips-locais
"""

from __future__ import annotations

import argparse
import io
import json
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

import config as cfg

CANDIDATOS_1T = {13: "LULA", 22: "FLÁVIO BOLSONARO", 15: "CANDIDATA 15", 30: "CANDIDATO 30",
                 45: "CANDIDATO 45", 16: "CANDIDATA 16", 21: "CANDIDATO 21", 80: "CANDIDATO 80"}
PESOS_ELIMINADOS = {15: .34, 30: .25, 45: .18, 16: .09, 21: .08, 80: .06}
ESPECIAIS = {95: "VOTO BRANCO", 96: "VOTO NULO", 97: "VOTO ANULADO E APURADO EM SEPARADO"}
CARGOS_OUTROS = {3: "GOVERNADOR", 5: "SENADOR", 6: "DEPUTADO FEDERAL"}
GERACAO = f"{cfg.MARCADOR_DEMO} 26/10/2026"


def _municipios(n_max: int | None, rng) -> pd.DataFrame:
    """Lista real de municípios (de-para em cache) ou, sem ela, uma lista fictícia."""
    if cfg.DEPARA_FILE.exists():
        dp = pd.read_csv(cfg.DEPARA_FILE)
        mun = dp.rename(columns={"codigo_tse": "CD_MUNICIPIO", "uf": "SG_UF",
                                 "nome_municipio": "NM_MUNICIPIO", "codigo_ibge": "CD_IBGE"})
    else:
        ufs = ["SP", "MG", "BA", "RS", "PE", "AM"]
        mun = pd.DataFrame({"CD_MUNICIPIO": np.arange(10001, 10001 + 60),
                            "SG_UF": np.repeat(ufs, 10),
                            "NM_MUNICIPIO": [f"MUNICIPIO {i}" for i in range(60)],
                            "capital": [1 if i % 10 == 0 else 0 for i in range(60)],
                            "CD_IBGE": np.nan})
    if n_max:
        mun = mun.sample(n=min(n_max, len(mun)), random_state=int(rng.integers(1e9)))
    exterior = pd.DataFrame({"CD_MUNICIPIO": [29505, 29530], "SG_UF": ["ZZ", "ZZ"],
                             "NM_MUNICIPIO": ["LISBOA", "MIAMI"], "capital": [0, 0], "CD_IBGE": np.nan})
    return pd.concat([mun, exterior], ignore_index=True)


def _centroides() -> dict:
    if not cfg.GEOJSON_FILE.exists():
        return {}
    gj = json.loads(cfg.GEOJSON_FILE.read_text(encoding="utf-8"))
    out = {}
    for f in gj["features"]:
        g = f["geometry"]
        anel = (g["coordinates"][0][0] if g["type"] == "MultiPolygon" else g["coordinates"][0])
        xy = np.asarray(anel, dtype=float)
        out[str(f["id"])] = (float(xy[:, 1].mean()), float(xy[:, 0].mean()))
    return out


def gerar_tabelas(escala: float = 0.05, n_municipios: int | None = None,
                  seed: int = 2026) -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    mun = _municipios(n_municipios, rng)
    centro = _centroides()
    efeito_uf = {uf: rng.normal(0, .10) for uf in mun["SG_UF"].unique()}

    vot, det, loc, tte = [], [], [], []
    for _, m in mun.iterrows():
        aptos_mun = int(rng.lognormal(9.2, 1.0)) + 1_500
        if m.get("capital", 0) == 1:
            aptos_mun *= 30
        n_sec = max(3, int(aptos_mun / 330 * escala))
        lean = .5 + efeito_uf[m["SG_UF"]] + rng.normal(0, .06)
        drift = rng.normal(.012, .03)
        abst_base = rng.uniform(.14, .26)
        perfil_elim = rng.dirichlet(np.array(list(PESOS_ELIMINADOS.values())) * 30)
        latc, lonc = centro.get(str(m.get("CD_IBGE", "")).split(".")[0], (-1.0, -1.0))
        n_locais = max(1, n_sec // 6)

        for s in range(n_sec + 1):  # +1: seção que só existe no 2T (criada para o 2T)
            zona, secao = 1 + s // 300, 1 + s % 300
            local = 1000 + (s % n_locais) * 10
            so_2t = s == n_sec
            if so_2t and rng.random() > .05:
                continue
            aptos = int(rng.integers(140, 420))
            agregada_2t = (not so_2t) and rng.random() < .004   # agregada à principal no 2T
            delta_tte = int(rng.integers(1, 15)) if rng.random() < .01 else 0
            transito = "S" if rng.random() < .002 else "N"
            for turno in (1, 2):
                if so_2t and turno == 1:
                    continue
                apt_t = aptos + (delta_tte if turno == 2 else 0)
                # Linha do cadastro de locais (todas as seções, inclusive agregadas)
                agreg = agregada_2t and turno == 2
                loc.append((turno, m["SG_UF"], m["CD_MUNICIPIO"], m["NM_MUNICIPIO"], zona, secao, local,
                            (latc + rng.normal(0, .02)) if latc != -1 else -1,
                            (lonc + rng.normal(0, .02)) if lonc != -1 else -1,
                            "Agregada" if agreg else "Principal",
                            (secao + 1 if secao < 300 else secao - 1) if agreg else secao, apt_t))
                if delta_tte and turno == 2:
                    tte.append(dict(NR_TURNO=2, SG_UF=m["SG_UF"], CD_MUNICIPIO=m["CD_MUNICIPIO"],
                                    NR_ZONA=zona, NR_SECAO=secao, QT_ELEITOR_TTE=delta_tte))
                if agregada_2t and turno == 2:
                    continue  # agregada: sem resultado próprio no 2T
                abst = int(apt_t * np.clip(abst_base + (.015 if turno == 2 else 0) + rng.normal(0, .02), .03, .6))
                comp = apt_t - abst
                brancos = int(comp * rng.uniform(.01, .03 if turno == 1 else .035))
                nulos = int(comp * rng.uniform(.02, .04 if turno == 1 else .05))
                anulados = 1 if rng.random() < .001 else 0
                validos = comp - brancos - nulos - anulados
                p_lula = float(np.clip(lean + (drift if turno == 2 else 0) + rng.normal(0, .04), .05, .95))
                if turno == 1:
                    outros = int(validos * rng.uniform(.04, .14))
                    resto = validos - outros
                    votos = {13: int(resto * p_lula)}
                    votos[22] = resto - votos[13]
                    for nr, v in zip(PESOS_ELIMINADOS, rng.multinomial(outros, perfil_elim)):
                        votos[nr] = int(v)
                else:
                    votos = {13: int(validos * p_lula)}
                    votos[22] = validos - votos[13]
                votos.update({95: brancos, 96: nulos, 97: anulados})
                # Tuplas (não dicts): usa bem menos memória em escala nacional
                base = (turno, m["SG_UF"], m["CD_MUNICIPIO"], m["NM_MUNICIPIO"], zona, secao)
                for nr, v in votos.items():
                    if v > 0:
                        vot.append(base + (nr, v, local))
                det.append(base + (apt_t, comp, abst, validos, brancos, nulos, anulados, transito))

    chaves = ["NR_TURNO", "SG_UF", "CD_MUNICIPIO", "NM_MUNICIPIO", "NR_ZONA", "NR_SECAO"]
    vot = pd.DataFrame(vot, columns=chaves + ["NR_VOTAVEL", "QT_VOTOS", "NR_LOCAL_VOTACAO"])
    nomes_vot = {**CANDIDATOS_1T, **ESPECIAIS}
    vot.insert(7, "NM_VOTAVEL", vot["NR_VOTAVEL"].map(nomes_vot))
    vot["NM_LOCAL_VOTACAO"] = "ESCOLA MODELO " + vot["NR_LOCAL_VOTACAO"].astype(str)
    vot["DS_LOCAL_VOTACAO_ENDERECO"] = "RUA DEMO, " + vot["NR_LOCAL_VOTACAO"].astype(str)
    det = pd.DataFrame(det, columns=chaves + ["QT_APTOS", "QT_COMPARECIMENTO", "QT_ABSTENCOES",
                                              "QT_VOTOS_NOMINAIS_VALIDOS", "QT_VOTOS_BRANCOS", "QT_VOTOS_NULOS",
                                              "QT_VOTOS_ANULADOS_APU_SEP", "ST_VOTO_EM_TRANSITO"])
    det.insert(6, "CD_CARGO", 1)
    det.insert(7, "DS_CARGO", "PRESIDENTE")
    det["QT_TOTAL_VOTOS_VALIDOS"] = det["QT_VOTOS_NOMINAIS_VALIDOS"]
    det["QT_VOTOS_NULOS_TECNICOS"] = 0
    det["QT_TOTAL_VOTOS_NULOS"] = det["QT_VOTOS_NULOS"]
    for df in (vot, det):
        df.insert(0, "ANO_ELEICAO", cfg.ANO)
        df.insert(0, "HH_GERACAO", "10:00:00")
        df.insert(0, "DT_GERACAO", GERACAO)
    vot["CD_CARGO"], vot["DS_CARGO"] = 1, "PRESIDENTE"

    # Agregados oficiais "munzona" DERIVADOS da base por seção (como no TSE)
    chaves_mz = ["DT_GERACAO", "HH_GERACAO", "ANO_ELEICAO", "NR_TURNO", "SG_UF", "CD_MUNICIPIO",
                 "NM_MUNICIPIO", "NR_ZONA", "CD_CARGO", "DS_CARGO"]
    vmz = (vot[vot["NR_VOTAVEL"] < cfg.NR_MIN_ESPECIAL]
           .groupby(chaves_mz + ["NR_VOTAVEL", "NM_VOTAVEL"], as_index=False)["QT_VOTOS"].sum()
           .rename(columns={"NR_VOTAVEL": "NR_CANDIDATO", "NM_VOTAVEL": "NM_URNA_CANDIDATO",
                            "QT_VOTOS": "QT_VOTOS_NOMINAIS_VALIDOS"}))
    vmz["QT_VOTOS_NOMINAIS"] = vmz["QT_VOTOS_NOMINAIS_VALIDOS"]
    qt = [c for c in det.columns if c.startswith("QT_")]
    dmz = det.groupby(chaves_mz, as_index=False)[qt].sum()
    dmz["QT_SECOES"] = det.groupby(chaves_mz).size().values

    # Outros cargos no detalhe (devem ser filtrados) + linha duplicada exata
    outros = []
    for cd, ds in CARGOS_OUTROS.items():
        outros.append(det.sample(frac=.3, random_state=cd).assign(CD_CARGO=cd, DS_CARGO=ds))
    duplicada = det.sample(n=1, random_state=7)
    det = pd.concat([det, *outros, duplicada], ignore_index=True)
    dmz_outros = dmz.sample(frac=.3, random_state=3).assign(CD_CARGO=3, DS_CARGO="GOVERNADOR")
    dmz = pd.concat([dmz, dmz_outros], ignore_index=True)

    loc = pd.DataFrame(loc, columns=["NR_TURNO", "SG_UF", "CD_MUNICIPIO", "NM_MUNICIPIO", "NR_ZONA", "NR_SECAO",
                                     "NR_LOCAL_VOTACAO", "NR_LATITUDE", "NR_LONGITUDE", "DS_TIPO_SECAO_AGREGADA",
                                     "NR_SECAO_PRINCIPAL", "QT_ELEITOR"])
    loc.insert(7, "NM_LOCAL_VOTACAO", "ESCOLA MODELO " + loc["NR_LOCAL_VOTACAO"].astype(str))
    loc.insert(8, "DS_ENDERECO", "RUA DEMO, " + loc["NR_LOCAL_VOTACAO"].astype(str))
    loc.insert(9, "NM_BAIRRO", "CENTRO")
    loc.insert(0, "AA_ELEICAO", cfg.ANO)
    tte = pd.DataFrame(tte if tte else [dict(NR_TURNO=2, SG_UF="SP", CD_MUNICIPIO=0, NR_ZONA=0,
                                             NR_SECAO=0, QT_ELEITOR_TTE=0)])
    return dict(votacao_secao=vot, detalhe_secao=det, votacao_munzona=vmz,
                detalhe_munzona=dmz, locais_votacao=loc, tte_secao=tte)


NOMES_ZIP = {
    "votacao_secao": ("DEMO_votacao_secao_{ano}_BR.zip", "votacao_secao_{ano}_BR.csv", False),
    "detalhe_secao": ("DEMO_detalhe_votacao_secao_{ano}.zip", "detalhe_votacao_secao_{ano}_{uf}.csv", True),
    "votacao_munzona": ("DEMO_votacao_candidato_munzona_{ano}.zip",
                        "votacao_candidato_munzona_{ano}_{uf}.csv", True),
    "detalhe_munzona": ("DEMO_detalhe_votacao_munzona_{ano}.zip", "detalhe_votacao_munzona_{ano}_{uf}.csv", True),
    "locais_votacao": ("DEMO_eleitorado_local_votacao_{ano}.zip", "eleitorado_local_votacao_{ano}.csv", False),
    "tte_secao": ("DEMO_transf_temporaria_secao_{ano}.zip", "transf_temporaria_secao_{ano}.csv", False),
}


def gravar_zips(tabelas: dict[str, pd.DataFrame], destino: Path) -> dict[str, Path]:
    destino.mkdir(parents=True, exist_ok=True)
    saida = {}
    for fonte, df in tabelas.items():
        nome_zip, nome_csv, por_uf = NOMES_ZIP[fonte]
        caminho = destino / nome_zip.format(ano=cfg.ANO)
        partes = (df.groupby("SG_UF") if por_uf else [("BR", df)])
        with zipfile.ZipFile(caminho, "w", zipfile.ZIP_DEFLATED) as zf:
            for uf, parte in partes:
                buf = io.StringIO()
                parte.to_csv(buf, sep=";", index=False, quoting=1)
                zf.writestr(nome_csv.format(ano=cfg.ANO, uf=uf), buf.getvalue().encode("latin-1"))
            zf.writestr("leiame.pdf", b"%PDF demo")
        saida[fonte] = caminho
    return saida


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--escala", type=float, default=0.05, help="fração das seções reais (0–1)")
    p.add_argument("--municipios", type=int, default=None, help="limita o nº de municípios")
    a = p.parse_args()
    tabs = gerar_tabelas(a.escala, a.municipios)
    zips = gravar_zips(tabs, cfg.caminhos("demo").criar().raw)
    for f, z in zips.items():
        print(f"{f:16s} {z.name:45s} {z.stat().st_size / 1e6:6.1f} MB")
    print(f"Seções 1T: {tabs['detalhe_secao'].query('CD_CARGO == 1 and NR_TURNO == 1').shape[0]:,}")
