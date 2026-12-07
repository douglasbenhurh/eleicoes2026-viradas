"""Fixtures dos testes: tudo roda em diretório temporário, sem rede e sem tocar em data/."""

from __future__ import annotations

import io
import sys
import zipfile
from pathlib import Path

import pandas as pd
import pytest

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))

import config as cfg  # noqa: E402


@pytest.fixture()
def dados_tmp(tmp_path, monkeypatch):
    """Redireciona data/ para um diretório temporário."""
    monkeypatch.setattr(cfg, "DATA_DIR", tmp_path / "data")
    return tmp_path


def escrever_zip(caminho: Path, arquivos: dict[str, pd.DataFrame]) -> Path:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(caminho, "w") as zf:
        for nome, df in arquivos.items():
            buf = io.StringIO()
            df.to_csv(buf, sep=";", index=False, quoting=1)
            zf.writestr(nome, buf.getvalue().encode("latin-1"))
    return caminho


def _vot(turno, sec, nr, nome, v, uf="SP", mun=71072, zona=1, local=1015):
    return dict(DT_GERACAO="DEMO", HH_GERACAO="00:00", NR_TURNO=turno, SG_UF=uf, CD_MUNICIPIO=mun,
                NM_MUNICIPIO="SÃO PAULO", NR_ZONA=zona, NR_SECAO=sec, CD_CARGO=1, DS_CARGO="PRESIDENTE",
                NR_VOTAVEL=nr, NM_VOTAVEL=nome, QT_VOTOS=v, NR_LOCAL_VOTACAO=local,
                NM_LOCAL_VOTACAO="ESCOLA", DS_LOCAL_VOTACAO_ENDERECO="RUA X")


def _det(turno, sec, aptos, comp, brancos, nulos, cargo=1, uf="SP", mun=71072, zona=1, anulados=0):
    return dict(DT_GERACAO="DEMO", NR_TURNO=turno, SG_UF=uf, CD_MUNICIPIO=mun, NM_MUNICIPIO="SÃO PAULO",
                NR_ZONA=zona, NR_SECAO=sec, CD_CARGO=cargo, DS_CARGO="PRESIDENTE", QT_APTOS=aptos,
                QT_COMPARECIMENTO=comp, QT_ABSTENCOES=aptos - comp, QT_VOTOS_BRANCOS=brancos,
                QT_VOTOS_NULOS=nulos, QT_TOTAL_VOTOS_NULOS=nulos, QT_VOTOS_ANULADOS_APU_SEP=anulados,
                ST_VOTO_EM_TRANSITO="N")


@pytest.fixture()
def mini_tse():
    """Três seções com valores conhecidos:
       seção 1: pareada; seção 2: pareada; seção 3: só no 1º turno (agregada no 2T).
    Inclui linha de outro cargo e uma linha duplicada exata no detalhe."""
    vot = [
        # seção 1 — 1T: Lula 40, Flávio 35, C15 10, C30 5, branco 3, nulo 4, anulado 1 (comp 98)
        _vot(1, 1, 13, "LULA", 40), _vot(1, 1, 22, "FLÁVIO BOLSONARO", 35), _vot(1, 1, 15, "CANDIDATA 15", 10),
        _vot(1, 1, 30, "CANDIDATO 30", 5), _vot(1, 1, 95, "VOTO BRANCO", 3), _vot(1, 1, 96, "VOTO NULO", 4),
        _vot(1, 1, 97, "VOTO ANULADO E APURADO EM SEPARADO", 1),
        # seção 1 — 2T: Lula 52, Flávio 40, branco 2, nulo 3 (comp 97)
        _vot(2, 1, 13, "LULA", 52), _vot(2, 1, 22, "FLÁVIO BOLSONARO", 40), _vot(2, 1, 95, "VOTO BRANCO", 2),
        _vot(2, 1, 96, "VOTO NULO", 3),
        # seção 2 — 1T: Lula 20, Flávio 50, C15 8 ; 2T: Lula 30, Flávio 52 (Flávio mantém)
        _vot(1, 2, 13, "LULA", 20), _vot(1, 2, 22, "FLÁVIO BOLSONARO", 50), _vot(1, 2, 15, "CANDIDATA 15", 8),
        _vot(2, 2, 13, "LULA", 30), _vot(2, 2, 22, "FLÁVIO BOLSONARO", 52),
        # seção 3 — só 1T: Lula 10, Flávio 12
        _vot(1, 3, 13, "LULA", 10), _vot(1, 3, 22, "FLÁVIO BOLSONARO", 12),
    ]
    det = [_det(1, 1, 120, 98, 3, 4, anulados=1), _det(2, 1, 120, 97, 2, 3),
           _det(1, 2, 100, 78, 0, 0), _det(2, 2, 100, 82, 0, 0),
           _det(1, 3, 30, 22, 0, 0),
           _det(1, 1, 120, 98, 3, 4, cargo=3, anulados=1),  # outro cargo: deve ser ignorado
           _det(2, 2, 100, 82, 0, 0)]                # duplicata exata: deve ser removida
    vot, det = pd.DataFrame(vot), pd.DataFrame(det)
    # munzona oficiais coerentes
    vmz = (vot[vot.NR_VOTAVEL < 90].groupby(["DT_GERACAO", "NR_TURNO", "SG_UF", "CD_MUNICIPIO", "NR_ZONA",
                                             "CD_CARGO", "NR_VOTAVEL"], as_index=False)["QT_VOTOS"].sum()
           .rename(columns={"NR_VOTAVEL": "NR_CANDIDATO", "QT_VOTOS": "QT_VOTOS_NOMINAIS_VALIDOS"}))
    d1 = det[det.CD_CARGO == 1].drop_duplicates()
    qt = [c for c in d1 if c.startswith("QT_")]
    dmz = d1.groupby(["DT_GERACAO", "NR_TURNO", "SG_UF", "CD_MUNICIPIO", "NR_ZONA", "CD_CARGO"], as_index=False)[qt].sum()
    loc = pd.DataFrame([dict(NR_TURNO=t, SG_UF="SP", CD_MUNICIPIO=71072, NR_ZONA=1, NR_SECAO=s,
                             NR_LOCAL_VOTACAO=1015, NM_LOCAL_VOTACAO="ESCOLA", DS_ENDERECO="RUA X",
                             NR_LATITUDE=-23.5, NR_LONGITUDE=-46.6,
                             DS_TIPO_SECAO_AGREGADA="Agregada" if (s == 3 and t == 2) else "Principal",
                             NR_SECAO_PRINCIPAL=2 if (s == 3 and t == 2) else s)
                        for t in (1, 2) for s in (1, 2, 3)])
    return dict(votacao_secao=vot, detalhe_secao=det, votacao_munzona=vmz, detalhe_munzona=dmz, locais_votacao=loc)


def montar_zips(tabs: dict, destino: Path, prefixo: str = "DEMO_") -> dict[str, Path]:
    nomes = {"votacao_secao": "votacao_secao_2026_BR", "detalhe_secao": "detalhe_votacao_secao_2026",
             "votacao_munzona": "votacao_candidato_munzona_2026", "detalhe_munzona": "detalhe_votacao_munzona_2026",
             "locais_votacao": "eleitorado_local_votacao_2026", "tte_secao": "transf_temporaria_secao_2026"}
    return {f: escrever_zip(destino / f"{prefixo}{nomes[f]}.zip", {f"{nomes[f]}_SP.csv": df})
            for f, df in tabs.items()}
