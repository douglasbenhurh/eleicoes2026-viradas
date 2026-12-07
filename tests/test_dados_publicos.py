"""Pacote público da base real: gate de status, conferência de SHA-256 e extração segura."""

import json
import zipfile

import pandas as pd
import pytest

import config as cfg
import dados_publicos as dp


def _base_real(status="APROVADO"):
    c = cfg.caminhos("real").criar()
    pd.DataFrame({"SG_UF": ["SP"], "LULA_2": [10]}).to_parquet(c.secoes, index=False)
    pd.DataFrame({"x": [1]}).to_parquet(c.analise / "resumo_tab.parquet", index=False)
    c.qualidade_json.write_text(json.dumps({"status": status, "itens": []}), encoding="utf-8")
    (c.staging / "trabalho.duckdb").write_bytes(b"nao publicar")
    return c


def test_empacota_e_baixa_com_sha_conferido(dados_tmp, monkeypatch):
    c = _base_real()
    zip_path, sha = dp.empacotar(dados_tmp / "pacote.zip")
    nomes = zipfile.ZipFile(zip_path).namelist()
    assert "real/base/secoes.parquet" in nomes and "real/qualidade.json" in nomes
    assert not any("staging" in n for n in nomes)

    monkeypatch.setattr(cfg, "DATA_DIR", dados_tmp / "outro")  # máquina sem base
    monkeypatch.setattr(cfg, "DADOS_URL", zip_path.as_uri())
    monkeypatch.setattr(cfg, "DADOS_SHA256", sha)
    assert dp.garantir_base() is True
    assert pd.read_parquet(cfg.caminhos("real").secoes)["LULA_2"].tolist() == [10]
    assert dp.garantir_base() is False  # já existe: não baixa de novo


def test_recusa_sha_divergente(dados_tmp, monkeypatch):
    _base_real()
    zip_path, _ = dp.empacotar(dados_tmp / "pacote.zip")
    monkeypatch.setattr(cfg, "DATA_DIR", dados_tmp / "outro")
    with pytest.raises(RuntimeError, match="não confere"):
        dp.baixar(zip_path.as_uri(), "0" * 64)
    assert not cfg.caminhos("real").secoes.exists()


def test_nao_publica_base_reprovada(dados_tmp):
    _base_real("REPROVADO")
    with pytest.raises(RuntimeError, match="REPROVADO"):
        dp.empacotar(dados_tmp / "pacote.zip")


def test_recusa_caminho_fora_de_data(dados_tmp):
    ruim = dados_tmp / "ruim.zip"
    with zipfile.ZipFile(ruim, "w") as zf:
        zf.writestr("../fora.txt", "x")
    with pytest.raises(RuntimeError, match="caminho inesperado"):
        dp._extrair(ruim, dados_tmp / "data")
