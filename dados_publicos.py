"""
dados_publicos.py — Pacote público da base REAL já processada.

Quem só quer abrir o painel não precisa baixar 1–2 GB do TSE nem rodar o
pipeline: a base por seção, os agregados, as análises e o relatório de
qualidade são publicados como um ZIP num release do GitHub.

    python dados_publicos.py empacotar            # gera data/dados_real.zip + .sha256
    python dados_publicos.py baixar               # baixa e extrai em data/ (confere o SHA-256)

O painel chama `garantir_base()` quando não há base local e o pacote está
configurado (ELEICOES_DADOS_URL e ELEICOES_DADOS_SHA256, ou os padrões de
config.py). O pacote só é montado se a auditoria estiver APROVADO ou
APROVADO COM RESSALVAS, e o download é recusado se o SHA-256 não bater.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import tempfile
import urllib.request
import zipfile
from pathlib import Path

import config as cfg

STATUS_PUBLICAVEIS = {"APROVADO", "APROVADO COM RESSALVAS"}
# Só o necessário para o painel: nada de staging, ZIPs brutos ou banco de trabalho
_ARQUIVOS_RAIZ = ("qualidade.json", "qualidade.md", "metadados.json", "info_base.json", "auditoria_esquema.json")
_PASTAS = ("base", "analise")
_COMPARTILHADO = ("municipios_br.geojson", "depara_tse_ibge.csv", "localidades_ibge.json")


def _sha256(caminho: Path) -> str:
    h = hashlib.sha256()
    with open(caminho, "rb") as f:
        for bloco in iter(lambda: f.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


def empacotar(destino: Path | None = None) -> tuple[Path, str]:
    """Monta o ZIP público da base real. Devolve (caminho, sha256)."""
    c = cfg.caminhos("real")
    if not c.qualidade_json.exists():
        raise RuntimeError("Base real sem relatório de qualidade: rode o pipeline antes.")
    status = json.loads(c.qualidade_json.read_text(encoding="utf-8"))["status"]
    if status not in STATUS_PUBLICAVEIS:
        raise RuntimeError(f"Auditoria com status {status}: a base não pode ser publicada.")

    destino = destino or cfg.DATA_DIR / "dados_real.zip"
    compartilhado = cfg.DATA_DIR / "compartilhado"
    with zipfile.ZipFile(destino, "w", zipfile.ZIP_STORED) as zf:  # Parquet já é comprimido
        for nome in _ARQUIVOS_RAIZ:
            if (c.raiz / nome).exists():
                zf.write(c.raiz / nome, f"real/{nome}")
        for pasta in _PASTAS:
            for p in sorted((c.raiz / pasta).glob("*")):
                if p.is_file():
                    zf.write(p, f"real/{pasta}/{p.name}")
        for nome in _COMPARTILHADO:
            if (compartilhado / nome).exists():
                zf.write(compartilhado / nome, f"compartilhado/{nome}")
    sha = _sha256(destino)
    destino.with_name(destino.name + ".sha256").write_text(f"{sha}  {destino.name}\n", encoding="utf-8")
    return destino, sha


def _extrair(zip_path: Path, raiz: Path) -> None:
    raiz_res = raiz.resolve()
    with zipfile.ZipFile(zip_path) as zf:
        for membro in zf.namelist():
            alvo = (raiz / membro).resolve()
            if not alvo.is_relative_to(raiz_res) or not membro.startswith(("real/", "compartilhado/")):
                raise RuntimeError(f"Pacote com caminho inesperado: {membro!r}")
        zf.extractall(raiz)


def baixar(url: str, sha256: str) -> None:
    """Baixa o pacote, confere o SHA-256 e extrai em data/. Falha alto em qualquer divergência."""
    if not sha256:
        raise RuntimeError("SHA-256 do pacote não configurado (ELEICOES_DADOS_SHA256).")
    cfg.DATA_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cfg.DATA_DIR) as tmp:
        arq = Path(tmp) / "dados_real.zip"
        with urllib.request.urlopen(url, timeout=600) as resp, open(arq, "wb") as f:
            shutil.copyfileobj(resp, f)
        obtido = _sha256(arq)
        if obtido != sha256.lower():
            raise RuntimeError(f"SHA-256 do pacote não confere: esperado {sha256}, obtido {obtido}.")
        _extrair(arq, cfg.DATA_DIR)


def garantir_base() -> bool:
    """Baixa a base pública se não houver base real local. Devolve True se baixou."""
    if cfg.caminhos("real").secoes.exists() or not cfg.DADOS_URL:
        return False
    baixar(cfg.DADOS_URL, cfg.DADOS_SHA256)
    return True


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("acao", choices=("empacotar", "baixar"))
    a = ap.parse_args()
    if a.acao == "empacotar":
        p, sha = empacotar()
        print(f"{p} ({p.stat().st_size / 1e6:.1f} MB)\nSHA-256: {sha}")
    else:
        baixar(cfg.DADOS_URL, cfg.DADOS_SHA256)
        print("Base real extraída em", cfg.DATA_DIR / "real")


if __name__ == "__main__":
    main()
