"""
pipeline.py — Orquestra extração, base por seção, qualidade, geolocalização e análises.

Uso (dados reais):
    python pipeline.py --modo real                     # baixa do TSE (com cache) e processa
    python pipeline.py --modo real --forcar-download   # ignora o cache
    python pipeline.py --modo real --usar-zips-locais  # usa ZIPs já colocados em data/real/raw/

Uso (demonstração — dados sintéticos, isolados em data/demo/):
    python pipeline.py --modo demo --gerar-demo

Sequência:
  1. Download/cópia dos ZIPs  ->  data/<modo>/raw/
  2. Staging com auditoria de esquema  ->  data/<modo>/staging/*.parquet
  3. Base por seção + agregações (DuckDB)  ->  data/<modo>/base/
  4. Relatório de qualidade (gate)  ->  data/<modo>/qualidade.{json,md}
  5. Geolocalização municipal
  6. Análises e estimativas (somente se o gate não reprovar)  ->  data/<modo>/analise/
"""

from __future__ import annotations

import argparse
import json
import logging
import time
from datetime import datetime
from pathlib import Path

import pandas as pd

import config as cfg
import extract
import geo
import qualidade
import transform

log = logging.getLogger("pipeline")


def localizar_zips(c: cfg.Caminhos, baixar: bool, forcar: bool, origem: Path | None = None) -> dict[str, Path]:
    """Mapeia fonte -> ZIP (ou pasta descompactada). Em modo real baixa do TSE;
    com `origem`, procura ali (ex.: a pasta Downloads) o ZIP ou a pasta de mesmo nome."""
    zips = {}
    pasta = Path(origem) if origem else c.raw
    for fonte, meta in cfg.FONTES.items():
        nome = Path(meta["url"]).name
        candidatos = sorted(pasta.glob(f"*{nome}"))
        candidatos += sorted(p for p in pasta.glob(f"*{Path(nome).stem}") if p.is_dir())
        if c.modo == "real":
            demo = [z for z in candidatos if extract.eh_arquivo_demo(z)]
            if demo:
                raise RuntimeError(f"Arquivo de demonstração dentro de data/real/raw: {demo}. Remova-o.")
            if baixar:
                try:
                    zips[fonte] = extract.baixar_arquivo(meta["url"], c.raw / nome, forcar)
                    continue
                except Exception as exc:  # noqa: BLE001
                    if meta["obrigatoria"]:
                        raise RuntimeError(f"Falha ao baixar fonte obrigatória {fonte}: {exc}") from exc
                    log.warning("Fonte opcional %s indisponível (%s) — seguindo sem ela.", fonte, exc)
                    continue
        else:
            candidatos = [z for z in candidatos if extract.eh_arquivo_demo(z)]
        if candidatos:
            # ZIP novo e pasta descompactada antiga podem conviver (o macOS descompacta
            # sozinho): vale o mais recente, e a escolha fica registrada no log.
            escolhido = max(candidatos, key=lambda p: (p.stat().st_mtime, p.suffix == ".zip"))
            if len(candidatos) > 1:
                log.info("%s: %d candidatos %s — usando o mais recente: %s", fonte, len(candidatos),
                         [p.name + ("/" if p.is_dir() else "") for p in candidatos], escolhido.name)
            zips[fonte] = escolhido
        elif meta["obrigatoria"]:
            dica = ("rode com --gerar-demo" if c.modo == "demo"
                    else f"coloque {nome} em {c.raw} ou rode sem --usar-zips-locais")
            raise FileNotFoundError(f"Fonte obrigatória {fonte} não encontrada ({dica}).")
    return zips


def executar(modo: str = "real", baixar: bool = True, forcar: bool = False,
             validar: bool = True, gerar_demo: bool = False, escala_demo: float = 0.05,
             origem: Path | None = None) -> dict:
    t0 = time.time()
    c = cfg.caminhos(modo).criar()
    log.info("===== MODO %s — dados em %s =====", modo.upper(), c.raiz)

    if modo == "demo" and gerar_demo:
        import gerar_dados_demo
        gerar_dados_demo.gravar_zips(gerar_dados_demo.gerar_tabelas(escala_demo), c.raw)

    # 1-2. Extração + staging com auditoria de esquema
    log.info("=== ETAPA 1: extração e auditoria de esquema ===")
    zips = localizar_zips(c, baixar=(modo == "real" and baixar and origem is None), forcar=forcar, origem=origem)
    for p in c.staging.glob("*.parquet"):  # staging sempre recriado (evita sobras de rodadas antigas)
        p.unlink()
    auditorias = {}
    for fonte, z in zips.items():
        try:
            auditorias[fonte] = extract.preparar_staging(fonte, z, c.staging / f"{fonte}.parquet")
        except extract.ErroEsquema as exc:
            if cfg.FONTES[fonte]["obrigatoria"]:
                raise
            log.warning("Fonte opcional %s ignorada: %s", fonte, exc)
    (c.raiz / "auditoria_esquema.json").write_text(
        json.dumps(auditorias, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    # 3. Base por seção
    log.info("=== ETAPA 2: base comparativa por seção ===")
    con = transform.conectar(c)
    info = transform.construir_base(con, c)
    transform.agregar(con, c, info["eliminados"])

    # 4. Qualidade
    log.info("=== ETAPA 3: relatório de qualidade ===")
    rel = qualidade.gerar_relatorio(con, c, auditorias, info, zips, validar=validar)

    # 5. Geolocalização municipal (centroides; zonas e seções NÃO recebem posição inventada)
    log.info("=== ETAPA 4: geolocalização municipal ===")
    mun = pd.read_parquet(c.agregado("municipio"))
    try:
        mun = geo.anexar_codigo_ibge(mun)
        malha = geo.carregar_geojson()
        mun = mun.merge(geo.centroides(malha), on="CD_IBGE", how="left")
    except Exception as exc:  # noqa: BLE001 — sem internet o resto continua
        log.warning("Geolocalização indisponível (%s). O mapa ficará desativado.", exc)
        mun["CD_IBGE"], mun["LAT"], mun["LON"] = pd.NA, float("nan"), float("nan")
    mun["PORTE"] = transform.classificar_porte(mun["APTOS_2"].fillna(mun["APTOS_1"])).astype(str)
    mun.to_parquet(c.agregado("municipio"), index=False)

    con.close()  # libera a memória do DuckDB antes das análises em pandas
    del con

    # 6. Análises — só com a base validada
    if rel["status"] == qualidade.REPROVADO:
        log.error("Relatório de qualidade REPROVADO — análises NÃO executadas. Veja %s", c.qualidade_md)
    else:
        log.info("=== ETAPA 5: investigações e estimativas ===")
        import analise
        analise.executar(c, info["eliminados"])

    meta = {"modo": modo, "status_qualidade": rel["status"], "processado_em": datetime.now().strftime("%d/%m/%Y %H:%M"),
            "fontes": {f: Path(z).name for f, z in zips.items()}, "eliminados": info["eliminados"],
            "n_secoes": info["n_secoes"], "delta_margem_nacional": info["delta_margem_nacional"],
            "url_dataset": cfg.URL_DATASET_RESULTADOS}
    c.meta_json.write_text(json.dumps(meta, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    log.info("Concluído em %.1f min — status %s. Rode: streamlit run app.py", (time.time() - t0) / 60, rel["status"])
    return meta


def main() -> None:
    p = argparse.ArgumentParser(description="Comparação 1T x 2T por seção — Presidente 2026 (TSE)")
    p.add_argument("--modo", choices=cfg.MODOS, default="real")
    p.add_argument("--usar-zips-locais", action="store_true", help="não baixa; usa data/<modo>/raw/")
    p.add_argument("--forcar-download", action="store_true", help="ignora o cache local")
    p.add_argument("--origem", type=Path, help="pasta com os ZIPs (ou as pastas descompactadas) já baixados")
    p.add_argument("--sem-validacao", action="store_true", help="pula a releitura independente da amostra")
    p.add_argument("--gerar-demo", action="store_true", help="(modo demo) gera os ZIPs sintéticos antes")
    p.add_argument("--escala-demo", type=float, default=0.05)
    p.add_argument("-v", "--verbose", action="store_true")
    a = p.parse_args()
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s", datefmt="%H:%M:%S")
    executar(a.modo, baixar=not a.usar_zips_locais, forcar=a.forcar_download,
             validar=not a.sem_validacao, gerar_demo=a.gerar_demo, escala_demo=a.escala_demo, origem=a.origem)


if __name__ == "__main__":
    main()
