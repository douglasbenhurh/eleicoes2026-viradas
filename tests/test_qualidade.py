"""Reconciliação com os agregados oficiais, validação independente e separação demo/real."""

import pandas as pd
import pytest

import config as cfg
import extract
import pipeline
import qualidade
import transform
from conftest import escrever_zip, montar_zips


def _rodar(tabs, modo="demo", prefixo="DEMO_", validar=True):
    c = cfg.caminhos(modo).criar()
    zips = montar_zips(tabs, c.raw, prefixo)
    auds = {f: extract.preparar_staging(f, z, c.staging / f"{f}.parquet") for f, z in zips.items()}
    con = transform.conectar(c)
    info = transform.construir_base(con, c)
    transform.agregar(con, c, info["eliminados"])
    return qualidade.gerar_relatorio(con, c, auds, info, zips, validar=validar), c, con


def test_base_coerente_e_aprovada(dados_tmp, mini_tse):
    rel, *_ = _rodar(mini_tse)
    falhas = [i for i in rel["itens"] if i["nivel"] == "FALHA"]
    assert rel["status"] != qualidade.REPROVADO, falhas
    rec = pd.DataFrame(rel["tabelas"]["reconciliacao_munzona"])
    assert (rec["DIFERENCA"] == 0).all()


def test_divergencia_com_munzona_reprova(dados_tmp, mini_tse):
    vmz = mini_tse["votacao_munzona"]
    vmz.loc[vmz.NR_CANDIDATO == 13, "QT_VOTOS_NOMINAIS_VALIDOS"] += 1   # 1 voto a mais no oficial
    rel, *_ = _rodar(mini_tse)
    assert rel["status"] == qualidade.REPROVADO
    assert any("CANDIDATO 13" in i["verificacao"] and i["nivel"] == "FALHA" for i in rel["itens"])


def test_abstencao_divergente_reprova(dados_tmp, mini_tse):
    dmz = mini_tse["detalhe_munzona"]
    dmz.loc[dmz.NR_TURNO == 2, "QT_ABSTENCOES"] += 5
    rel, *_ = _rodar(mini_tse)
    assert rel["status"] == qualidade.REPROVADO


def test_turno_ausente_reprova(dados_tmp, mini_tse):
    for f in ("votacao_secao", "detalhe_secao", "votacao_munzona", "detalhe_munzona"):
        mini_tse[f] = mini_tse[f][mini_tse[f].NR_TURNO == 1]
    rel, *_ = _rodar(mini_tse)
    assert rel["status"] == qualidade.REPROVADO
    assert any(i["grupo"] == "Cobertura" and i["nivel"] == "FALHA" for i in rel["itens"])


def test_validacao_independente_detecta_adulteracao(dados_tmp, mini_tse):
    rel, c, con = _rodar(mini_tse, validar=False)
    # Adultera a base (simula erro de agregação) e revalida contra o ZIP original
    con.execute("UPDATE secoes SET LULA_2 = LULA_2 + 1 WHERE NR_SECAO = 1")
    zips = {f: next(c.raw.glob(f"*{n}*.zip")) for f, n in
            (("votacao_secao", "_votacao_secao_2026_BR"), ("detalhe_secao", "detalhe_votacao_secao"))}
    r = qualidade.Relatorio()
    res = qualidade.validar_amostra(r, con, zips, n=10)
    assert r.status == qualidade.REPROVADO
    assert (~res["CONFERE"]).sum() == 1


def test_validacao_independente_confere_base_integra(dados_tmp, mini_tse):
    rel, *_ = _rodar(mini_tse)
    item = next(i for i in rel["itens"] if i["grupo"] == "Validação independente")
    assert item["nivel"] == "OK" and item["valor"] == 0


def test_modo_real_recusa_arquivos_demo(dados_tmp, mini_tse):
    c = cfg.caminhos("real").criar()
    montar_zips(mini_tse, c.raw, prefixo="DEMO_")
    with pytest.raises(RuntimeError, match="demonstração"):
        pipeline.localizar_zips(c, baixar=False, forcar=False)


def test_modo_real_reprova_conteudo_demo(dados_tmp, mini_tse):
    # Arquivos sem prefixo DEMO_, mas com o marcador DEMO no conteúdo
    rel, *_ = _rodar(mini_tse, modo="real", prefixo="")
    assert rel["status"] == qualidade.REPROVADO
    assert any(i["grupo"] == "Separação demo/real" for i in rel["itens"] if i["nivel"] == "FALHA")


def test_diretorios_separados(dados_tmp):
    assert cfg.caminhos("real").raiz != cfg.caminhos("demo").raiz
    assert cfg.caminhos("real").secoes.parent.parent.name == "real"


def test_esquema_sem_campo_obrigatorio(dados_tmp, mini_tse, tmp_path):
    z = escrever_zip(tmp_path / "x.zip", {"x.csv": mini_tse["votacao_secao"].drop(columns="QT_VOTOS")})
    with pytest.raises(extract.ErroEsquema, match="QT_VOTOS"):
        extract.preparar_staging("votacao_secao", z, tmp_path / "x.parquet")


def test_esquema_nome_alternativo_e_falha_numerica(dados_tmp, mini_tse, tmp_path):
    v = mini_tse["votacao_munzona"].rename(columns={"NR_CANDIDATO": "NR_VOTAVEL"}).astype({"QT_VOTOS_NOMINAIS_VALIDOS": object})
    v.loc[0, "QT_VOTOS_NOMINAIS_VALIDOS"] = "#NULO#"
    z = escrever_zip(tmp_path / "y.zip", {"y.csv": v})
    aud = extract.preparar_staging("votacao_munzona", z, tmp_path / "y.parquet")
    assert "NR_CANDIDATO" in aud["colunas_staging"]
    assert aud["falhas_numericas"].get("QT_VOTOS_NOMINAIS_VALIDOS") == 1
    assert aud["exemplos_falhas"]["QT_VOTOS_NOMINAIS_VALIDOS"] == ["#NULO#"]


def test_consolidado_nao_conta_em_dobro(dados_tmp, mini_tse, tmp_path):
    v = mini_tse["votacao_secao"]
    z = escrever_zip(tmp_path / "z.zip", {"votacao_secao_2026_SP.csv": v, "votacao_secao_2026_BRASIL.csv": v})
    aud = extract.preparar_staging("votacao_secao", z, tmp_path / "z.parquet")
    assert aud["membros_lidos"] == ["votacao_secao_2026_BRASIL.csv"]
    assert aud["linhas_staging"] == len(v)


def test_sem_coluna_de_cargo_e_erro(dados_tmp, mini_tse, tmp_path):
    d = mini_tse["detalhe_secao"].drop(columns=["CD_CARGO", "DS_CARGO"])
    z = escrever_zip(tmp_path / "d.zip", {"d.csv": d})
    with pytest.raises(extract.ErroEsquema, match="CD_CARGO"):
        extract.preparar_staging("detalhe_secao", z, tmp_path / "d.parquet")


def test_quantidade_vazia_conta_como_falha_e_reprova(dados_tmp, mini_tse):
    v = mini_tse["votacao_secao"].astype({"QT_VOTOS": object})
    v.loc[0, "QT_VOTOS"] = ""
    mini_tse["votacao_secao"] = v
    rel, *_ = _rodar(mini_tse, validar=False)
    assert rel["status"] == qualidade.REPROVADO
    assert any("vazios" in i["verificacao"] and i["nivel"] == "FALHA" for i in rel["itens"])


def test_quantidade_negativa_critica_reprova(dados_tmp, mini_tse):
    mini_tse["detalhe_secao"].loc[0, "QT_APTOS"] = -1
    rel, *_ = _rodar(mini_tse, validar=False)
    assert rel["status"] == qualidade.REPROVADO


def test_prefere_br_sobre_brasil_e_le_pasta_descompactada(dados_tmp, mini_tse, tmp_path):
    # Layout real do detalhe 2026: CSV por UF + _BR (Presidente) + _BRASIL (tudo) na mesma pasta
    d = mini_tse["detalhe_secao"]
    pasta = tmp_path / "detalhe_votacao_secao_2026"
    pasta.mkdir()
    for nome in ("detalhe_votacao_secao_2026_SP.csv", "detalhe_votacao_secao_2026_BR.csv",
                 "detalhe_votacao_secao_2026_BRASIL.csv"):
        d.to_csv(pasta / nome, sep=";", index=False, quoting=1, encoding="latin-1")
    aud = extract.preparar_staging("detalhe_secao", pasta, tmp_path / "d.parquet")
    assert aud["membros_lidos"] == ["detalhe_votacao_secao_2026_BR.csv"]
    assert aud["linhas_lidas"] == len(d)


def test_origem_prefere_o_mais_recente_entre_zip_e_pasta(dados_tmp, mini_tse, tmp_path):
    # Caso real: pasta descompactada antiga (só 1º turno) ao lado de um ZIP novo (dois turnos)
    import os
    import time
    c = cfg.caminhos("real").criar()
    origem = tmp_path / "Downloads"
    origem.mkdir()
    zips = montar_zips(mini_tse, origem, prefixo="")
    alvo = zips["votacao_secao"]
    pasta = origem / alvo.stem
    pasta.mkdir()
    (pasta / "votacao_secao_2026_BR.csv").write_text("x")
    antigo = time.time() - 3600
    os.utime(pasta, (antigo, antigo))
    escolhidos = pipeline.localizar_zips(c, baixar=False, forcar=False, origem=origem)
    assert escolhidos["votacao_secao"] == alvo
    os.utime(pasta, None)                        # agora a pasta é a mais nova
    os.utime(alvo, (antigo, antigo))
    assert pipeline.localizar_zips(c, baixar=False, forcar=False, origem=origem)["votacao_secao"] == pasta
