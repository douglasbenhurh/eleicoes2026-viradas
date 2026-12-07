"""Agregação, deduplicação, classificação e correspondência entre turnos."""

import pandas as pd
import pytest

import config as cfg
import extract
import qualidade
import transform
from conftest import montar_zips


def _processar(tabs, chunksize=3, modo="demo"):
    c = cfg.caminhos(modo).criar()
    zips = montar_zips(tabs, c.raw)
    auds = {f: extract.preparar_staging(f, z, c.staging / f"{f}.parquet", chunksize=chunksize)
            for f, z in zips.items()}
    con = transform.conectar(c)
    info = transform.construir_base(con, c)
    transform.agregar(con, c, info["eliminados"])
    return c, con, info, auds, zips


def test_valores_por_secao(dados_tmp, mini_tse):
    c, con, info, auds, _ = _processar(mini_tse)
    s = pd.read_parquet(c.secoes).set_index("NR_SECAO")
    # chunksize=3 força seções quebradas entre pedaços
    assert s.loc[1, "LULA_1"] == 40 and s.loc[1, "LULA_2"] == 52
    assert s.loc[1, "FLAVIO_1"] == 35 and s.loc[1, "FLAVIO_2"] == 40
    assert s.loc[1, "C15_1"] == 10 and s.loc[1, "C30_1"] == 5 and s.loc[1, "OUTROS_1"] == 15
    assert s.loc[1, "BRANCOS_1"] == 3 and s.loc[1, "NULOS_1"] == 4 and s.loc[1, "ANULADOS_1"] == 1
    assert s.loc[1, "VOTOS_TOTAL_1"] == 98 == s.loc[1, "COMPARECIMENTO_1"]
    assert s.loc[1, "ABSTENCOES_1"] == 22 and s.loc[1, "APTOS_2"] == 120
    assert s.loc[1, "D_MARGEM_VOTOS"] == (52 - 40) - (40 - 35)
    assert s.loc[1, "INVERSAO"] == "Mantida" and s.loc[1, "LIDER_1"] == "Lula"
    assert s.loc[2, "D_LULA"] == 10 and s.loc[2, "D_FLAVIO"] == 2


def test_percentuais_com_denominador_explicito(dados_tmp, mini_tse):
    c, *_ = _processar(mini_tse)
    s = pd.read_parquet(c.secoes).set_index("NR_SECAO").loc[1]
    assert s["PA_LULA_1"] == pytest.approx(40 / 120 * 100)
    assert s["PC_LULA_1"] == pytest.approx(40 / 98 * 100)
    assert s["PV_LULA_1"] == pytest.approx(40 / 90 * 100)
    assert s["DPV_MARGEM"] == pytest.approx((52 - 40) / 92 * 100 - (40 - 35) / 90 * 100)


def test_duplicata_exata_e_outro_cargo(dados_tmp, mini_tse):
    c, con, info, auds, _ = _processar(mini_tse)
    assert info["dedup"]["detalhe_secao"]["duplicatas_exatas_removidas"] == 1
    assert auds["detalhe_secao"]["cargos"] == {"1": 6, "3": 1}
    s = pd.read_parquet(c.secoes).set_index("NR_SECAO")
    assert s.loc[2, "APTOS_2"] == 100          # não dobrou com a duplicata
    assert not s["F_DETALHE_CONFLITANTE"].any()


def test_secao_so_em_um_turno_e_preservada(dados_tmp, mini_tse):
    c, *_ = _processar(mini_tse)
    s = pd.read_parquet(c.secoes).set_index("NR_SECAO")
    assert s.loc[3, "STATUS_PAREAMENTO"] == "SO_1T"
    assert "Agregada no 2º turno à seção 2" in s.loc[3, "DIAGNOSTICO_PAREAMENTO"]
    assert not s.loc[3, "COMPARAVEL"]
    br = pd.read_parquet(c.agregado("brasil")).iloc[0]
    # Totais incluem a seção não pareada (batem com o oficial)
    assert br["LULA_1"] == 40 + 20 + 10 and br["LULA_2"] == 52 + 30
    assert br["N_PAREADAS"] == 2 and br["N_SO_1T"] == 1
    # Soma das contribuições = mudança nacional exata da margem
    assert s["CONTRIB_MARGEM"].sum() == br["D_MARGEM_VOTOS"]


def test_identidade_contabil_fecha(dados_tmp, mini_tse):
    c, *_ = _processar(mini_tse)
    a = pd.read_parquet(c.agregado("brasil")).iloc[0]
    lhs = a["D_LULA"] + a["D_FLAVIO"]
    rhs = (a["OUTROS_1"] - (a["OUTROS_2"] or 0) + a["D_VOTOS_TOTAL"] - a["D_BRANCOS"] - a["D_NULOS"]
           - a["D_ANULADOS"])
    assert lhs == rhs
    assert a["D_COMPARECIMENTO"] == a["D_APTOS"] - a["D_ABSTENCOES"]


def test_classificacao_pelo_nome(dados_tmp, mini_tse):
    c, con, *_ = _processar(mini_tse)
    v = con.execute("SELECT NR_VOTAVEL, CATEGORIA FROM votaveis WHERE NR_TURNO = 1").df()
    cat = dict(zip(v.NR_VOTAVEL, v.CATEGORIA))
    assert cat == {13: "LULA", 22: "FLAVIO", 15: "CANDIDATO", 30: "CANDIDATO", 95: "BRANCO", 96: "NULO",
                   97: "ANULADO"}


def test_nome_do_finalista_errado_reprova(dados_tmp, mini_tse):
    mini_tse["votacao_secao"].loc[mini_tse["votacao_secao"].NR_VOTAVEL == 22, "NM_VOTAVEL"] = "OUTRA PESSOA"
    c, con, info, auds, zips = _processar(mini_tse)
    rel = qualidade.gerar_relatorio(con, c, auds, info, zips, validar=False)
    assert rel["status"] == qualidade.REPROVADO


def test_candidato_sem_voto_vira_zero(dados_tmp, mini_tse):
    # Seção 2 não tem linha do candidato 30 (o TSE omite votáveis sem voto)
    c, *_ = _processar(mini_tse)
    s = pd.read_parquet(c.secoes).set_index("NR_SECAO")
    assert s.loc[2, "C30_1"] == 0 and s.loc[2, "C15_1"] == 8


def test_coordenada_marcador_menos_um_e_descartada(dados_tmp, mini_tse):
    loc = mini_tse["locais_votacao"]
    loc.loc[loc.NR_SECAO == 2, ["NR_LATITUDE", "NR_LONGITUDE"]] = [-1, -1]
    c, *_ = _processar(mini_tse)
    s = pd.read_parquet(c.secoes).set_index("NR_SECAO")
    assert pd.isna(s.loc[2, "LAT_LOCAL"]) and pd.isna(s.loc[2, "LON_LOCAL"])
    assert s.loc[1, "LAT_LOCAL"] == pytest.approx(-23.5)


def test_candidatura_sem_validade_vira_nulo_tecnico(dados_tmp, mini_tse):
    """Candidato com votos por seção mas sem votos válidos no munzona oficial
    (ex.: candidatura indeferida) -> NULO TÉCNICO, fora dos válidos (caso real de 2026)."""
    import qualidade
    from conftest import _vot
    from test_qualidade import _rodar
    vot = pd.concat([mini_tse["votacao_secao"], pd.DataFrame([_vot(1, 2, 28, "CANDIDATO INDEFERIDO", 2)])],
                    ignore_index=True)
    mini_tse["votacao_secao"] = vot
    det = mini_tse["detalhe_secao"]
    m = (det.NR_TURNO == 1) & (det.NR_SECAO == 2) & (det.CD_CARGO == 1)
    det.loc[m, "QT_COMPARECIMENTO"] += 2
    det.loc[m, "QT_ABSTENCOES"] -= 2
    dmz = mini_tse["detalhe_munzona"]
    t1 = dmz.NR_TURNO == 1
    dmz.loc[t1, ["QT_COMPARECIMENTO"]] += 2
    dmz.loc[t1, ["QT_ABSTENCOES"]] -= 2
    dmz["QT_VOTOS_NULOS_TECNICOS"] = 0
    dmz.loc[t1, "QT_VOTOS_NULOS_TECNICOS"] = 2
    dmz.loc[t1, "QT_TOTAL_VOTOS_NULOS"] += 2      # total oficial de nulos inclui os técnicos
    # munzona oficial: o nº 28 não aparece (votos não válidos)

    rel, c, con = _rodar(mini_tse)
    falhas = [i for i in rel["itens"] if i["nivel"] == "FALHA"]
    assert rel["status"] != qualidade.REPROVADO, falhas
    cand = pd.read_parquet(c.candidatos)
    assert cand.query("NR_VOTAVEL == 28")["CATEGORIA"].tolist() == ["NULO_TECNICO"]
    s = pd.read_parquet(c.secoes).set_index("NR_SECAO")
    assert s.loc[2, "NULOS_TEC_1"] == 2 and s.loc[2, "OUTROS_1"] == 8
    assert s.loc[2, "VALIDOS_1"] == 20 + 50 + 8                 # técnicos fora dos válidos
    assert "C28_1" not in s.columns                              # não é "eliminado"
    rec = pd.DataFrame(rel["tabelas"]["reconciliacao_munzona"])
    assert (rec["DIFERENCA"] == 0).all()
    assert "NULOS_TEC x QT_VOTOS_NULOS_TECNICOS" in set(rec["VARIAVEL"])
    item = next(i for i in rel["itens"] if i["verificacao"].startswith("Candidaturas sem validade"))
    assert item["valor"] == 2
    val = next(i for i in rel["itens"] if i["grupo"] == "Validação independente")
    assert val["nivel"] == "OK"


def test_turno_sem_munzona_nao_e_reconciliado_contra_zero(dados_tmp, mini_tse):
    import qualidade
    from test_qualidade import _rodar
    for f in ("votacao_munzona", "detalhe_munzona"):
        mini_tse[f] = mini_tse[f][mini_tse[f].NR_TURNO == 1]
    rel, *_ = _rodar(mini_tse, validar=False)
    assert rel["status"] == qualidade.REPROVADO
    assert any(i["verificacao"] == "2º turno — sem agregado oficial" and i["nivel"] == "FALHA" for i in rel["itens"])
    rec = pd.DataFrame(rel["tabelas"]["reconciliacao_munzona"])
    assert set(rec["NR_TURNO"]) == {1} and (rec["DIFERENCA"] == 0).all()


def test_retomar_construcao_reproduz_a_base(dados_tmp, mini_tse):
    import extract
    import transform
    from conftest import montar_zips
    c = cfg.caminhos("demo").criar()
    zips = montar_zips(mini_tse, c.raw)
    for f, z in zips.items():
        extract.preparar_staging(f, z, c.staging / f"{f}.parquet")
    con = transform.conectar(c)
    transform.construir_base(con, c)
    a = pd.read_parquet(c.secoes)
    con.execute("DROP TABLE secoes")          # simula interrupção antes do último passo
    con.close()
    con = transform.conectar(c, retomar=True)
    info = transform.construir_base(con, c, retomar=True)
    b = pd.read_parquet(c.secoes)
    pd.testing.assert_frame_equal(a, b)
    assert info["n_secoes"] == {"PAREADA": 2, "SO_1T": 1}
