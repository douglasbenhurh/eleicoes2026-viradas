"""
config.py — Parâmetros centrais do projeto.

Tudo que pode mudar entre execuções (URLs, códigos, limiares de qualidade,
caminhos) fica aqui, para que os demais módulos não tenham "números mágicos".

Fase 2: os dados REAIS e os de DEMONSTRAÇÃO ficam em diretórios totalmente
separados (data/real/... e data/demo/...). Nenhum módulo grava fora do
diretório do seu modo, e o pipeline em modo real recusa arquivos de demo.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

# ---------------------------------------------------------------------------
# Caminhos
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
MODOS = ("real", "demo")


@dataclass(frozen=True)
class Caminhos:
    """Todos os caminhos de um modo de execução ('real' ou 'demo')."""
    modo: str

    @property
    def raiz(self) -> Path: return DATA_DIR / self.modo
    @property
    def raw(self) -> Path: return self.raiz / "raw"            # ZIPs originais (intocados)
    @property
    def staging(self) -> Path: return self.raiz / "staging"    # linhas brutas filtradas (Parquet)
    @property
    def base(self) -> Path: return self.raiz / "base"          # tabelas analíticas
    @property
    def analise(self) -> Path: return self.raiz / "analise"    # resultados das investigações
    @property
    def qualidade_json(self) -> Path: return self.raiz / "qualidade.json"
    @property
    def qualidade_md(self) -> Path: return self.raiz / "qualidade.md"
    @property
    def meta_json(self) -> Path: return self.raiz / "metadados.json"

    # Tabelas da base (todas derivadas da base por seção)
    @property
    def secoes(self) -> Path: return self.base / "secoes.parquet"
    @property
    def candidatos(self) -> Path: return self.base / "candidatos.parquet"
    @property
    def locais(self) -> Path: return self.base / "locais.parquet"
    def agregado(self, nivel: str) -> Path: return self.base / f"agregado_{nivel}.parquet"

    def criar(self) -> "Caminhos":
        for d in (self.raw, self.staging, self.base, self.analise):
            d.mkdir(parents=True, exist_ok=True)
        return self


def caminhos(modo: str) -> Caminhos:
    if modo not in MODOS:
        raise ValueError(f"Modo inválido: {modo!r}. Use um de {MODOS}.")
    return Caminhos(modo)


# Recursos compartilhados que não são dados eleitorais (malha e de-para)
COMPARTILHADO_DIR = DATA_DIR / "compartilhado"
COMPARTILHADO_DIR.mkdir(parents=True, exist_ok=True)
GEOJSON_FILE = COMPARTILHADO_DIR / "municipios_br.geojson"
DEPARA_FILE = COMPARTILHADO_DIR / "depara_tse_ibge.csv"
LOCALIDADES_IBGE_FILE = COMPARTILHADO_DIR / "localidades_ibge.json"

# Marcador gravado pelos dados de demonstração (coluna DT_GERACAO e nome dos ZIPs)
MARCADOR_DEMO = "DEMO"

# ---------------------------------------------------------------------------
# Fontes de dados — Portal de Dados Abertos do TSE
# https://dadosabertos.tse.jus.br/dataset/resultados-2026
# https://dadosabertos.tse.jus.br/dataset/eleitorado-2026
# ---------------------------------------------------------------------------
ANO = 2026
TSE_CDN = "https://cdn.tse.jus.br/estatistica/sead/odsele"
URL_DATASET_RESULTADOS = f"https://dadosabertos.tse.jus.br/dataset/resultados-{ANO}"

# Cada fonte: url, se é obrigatória e para que serve.
FONTES = {
    # Votos por votável (candidatos, brancos, nulos...) por seção — só Presidente.
    # Atualizado ao final de cada turno.
    "votacao_secao": dict(
        url=f"{TSE_CDN}/votacao_secao/votacao_secao_{ANO}_BR.zip", obrigatoria=True),
    # Aptos, comparecimento, abstenções, brancos, nulos... por seção e cargo.
    "detalhe_secao": dict(
        url=f"{TSE_CDN}/detalhe_votacao_secao/detalhe_votacao_secao_{ANO}.zip", obrigatoria=True),
    # Agregados OFICIAIS por município/zona — usados para reconciliação independente.
    "votacao_munzona": dict(
        url=f"{TSE_CDN}/votacao_candidato_munzona/votacao_candidato_munzona_{ANO}.zip",
        obrigatoria=True),
    "detalhe_munzona": dict(
        url=f"{TSE_CDN}/detalhe_votacao_munzona/detalhe_votacao_munzona_{ANO}.zip",
        obrigatoria=True),
    # Opcionais (enriquecem o diagnóstico; o pipeline funciona sem eles)
    # Locais de votação: endereço, coordenadas e seções agregadas -> seção principal.
    "locais_votacao": dict(
        url=f"{TSE_CDN}/eleitorado_locais_votacao/eleitorado_local_votacao_{ANO}.zip",
        obrigatoria=False),
    # Transferência temporária de eleitores por seção (explica variação de aptos).
    "tte_secao": dict(
        url=f"{TSE_CDN}/perfil_eleitor_tte/transf_temporaria_secao_{ANO}.zip",
        obrigatoria=False),
}

# Padrão dos CSVs do TSE
TSE_CSV_KWARGS = dict(sep=";", encoding="latin-1", quotechar='"')

# Linhas por pedaço na leitura (texto puro antes da conversão: ~1 GB de RAM por
# milhão de linhas). Ajustável sem editar código: ELEICOES_CHUNKSIZE=100000
import os as _os_mem
CHUNKSIZE = int(_os_mem.environ.get("ELEICOES_CHUNKSIZE", "250000"))
# Teto de memória do DuckDB (o excedente vai para arquivos temporários em disco).
# Ajustável: ELEICOES_DUCKDB_MEM=4GB
DUCKDB_MEMORIA = _os_mem.environ.get("ELEICOES_DUCKDB_MEM", "1GB")
# Menos threads = menos memória simultânea (ELEICOES_DUCKDB_THREADS=2); vazio = padrão do DuckDB
DUCKDB_THREADS = _os_mem.environ.get("ELEICOES_DUCKDB_THREADS", "")


def trabalho_dir(c: "Caminhos") -> Path:
    """Diretório do banco DuckDB de trabalho e dos temporários.

    Padrão: <modo>/staging. ELEICOES_TRABALHO_DIR=/outro/lugar move-o (um
    subdiretório por modo é criado), p.ex. para um disco com mais espaço ou uma
    pasta onde é permitido apagar arquivos.
    """
    alt = _os_mem.environ.get("ELEICOES_TRABALHO_DIR")
    return Path(alt) / c.modo if alt else c.staging

# ---------------------------------------------------------------------------
# Esquema esperado (nomes alternativos aceitos para cada campo lógico).
# A auditoria registra o esquema REAL encontrado; se um campo obrigatório não
# for achado por nenhum dos nomes, o pipeline para com erro explícito.
# ---------------------------------------------------------------------------
CHAVES_SECAO = ["NR_TURNO", "SG_UF", "CD_MUNICIPIO", "NR_ZONA", "NR_SECAO"]

CD_CARGO_PRESIDENTE = 1

# Identificação dos finalistas — CONFERIDA contra NM_VOTAVEL na auditoria.
NR_LULA = 13
NR_FLAVIO = 22
PADRAO_NOME_LULA = r"LULA"
PADRAO_NOME_FLAVIO = r"FL[AÁ]VIO"

# Votáveis especiais: classificados pelo NOME presente no arquivo (não pelo código).
# Códigos >= este valor não são candidatos.
NR_MIN_ESPECIAL = 90

# ---------------------------------------------------------------------------
# Qualidade — limiares do gate de integridade
# ---------------------------------------------------------------------------
# Observação oficial do TSE (página do dataset Resultados 2026): 39 registros de
# eleitores em transferência temporária permaneceram também vinculados às seções
# de origem; os arquivos apresentam 158.745.502 aptos, e o quantitativo efetivo
# é 158.745.463.
APTOS_INFORMADO_ARQUIVOS = 158_745_502
DUPLICADOS_TTE = 39
APTOS_EFETIVO = APTOS_INFORMADO_ARQUIVOS - DUPLICADOS_TTE

# Fração máxima de seções com inconsistência interna (votos x detalhe) aceita
# como "ressalva" (acima disso o relatório reprova).
TOL_FRACAO_SECOES_INCONSISTENTES = 0.001
# Seções na amostra de validação independente (relida do ZIP original com o
# módulo csv da biblioteca padrão, sem pandas).
N_AMOSTRA_VALIDACAO = 300
SEMENTE = 2026

# Referências públicas divulgadas pelo TSE (notícias oficiais). São apenas
# INFORMATIVAS: a reconciliação formal é contra os arquivos munzona.
REFERENCIAS_TSE = {
    1: dict(fonte="tse.jus.br — notícia 'Flávio Bolsonaro e Lula vão disputar o 2º turno' "
                  "(99,99% das urnas apuradas)",
            FLAVIO=56_104_268, LULA=53_876_617, BRANCOS=2_300_781, NULOS=3_674_149),
    2: dict(fonte="tse.jus.br — notícia 'Presidente do TSE anuncia reeleição de Lula' (26/10/2026)",
            LULA=64_256_232, FLAVIO=59_826_041),
}

# ---------------------------------------------------------------------------
# Análise
# ---------------------------------------------------------------------------
# Variação relativa de aptos entre turnos acima da qual a seção é marcada como
# "eleitorado alterado" e sai das análises de associação e inferência.
LIMIAR_ELEITORADO_ESTAVEL = 0.02
# Limiar de |z robusto| para "mudança atípica"
LIMIAR_Z_ATIPICO = 4.0
# Bootstrap da inferência ecológica (reamostragem por município)
N_BOOTSTRAP = 300
# Quantos candidatos eliminados entram individualmente na inferência
N_ELIMINADOS_INDIVIDUAIS = 3

# UFs fora do mapa (ZZ = exterior, sem município IBGE)
UFS_EXCLUIR_MAPA = {"ZZ"}

FAIXAS_PORTE = [
    (0, 10_000, "1. Até 10 mil eleitores"),
    (10_000, 50_000, "2. 10 a 50 mil"),
    (50_000, 200_000, "3. 50 a 200 mil"),
    (200_000, 1_000_000, "4. 200 mil a 1 milhão"),
    (1_000_000, float("inf"), "5. Mais de 1 milhão"),
]

# ---------------------------------------------------------------------------
# Geolocalização municipal
# ---------------------------------------------------------------------------
URL_DEPARA_TSE_IBGE = (
    "https://raw.githubusercontent.com/betafcc/Municipios-Brasileiros-TSE/"
    "master/municipios_brasileiros_tse.csv"
)
URLS_GEOJSON_IBGE = [
    "https://servicodados.ibge.gov.br/api/v4/malhas/paises/BR"
    "?intrarregiao=municipio&formato=application/vnd.geo+json&qualidade=minima",
    "https://servicodados.ibge.gov.br/api/v3/malhas/paises/BR"
    "?intrarregiao=municipio&formato=application/vnd.geo+json&qualidade=minima",
    "https://raw.githubusercontent.com/tbrugz/geodata-br/master/geojson/geojs-100-mun.json",
]
GEOJSON_CASAS_DECIMAIS = 3
# Fundo dos mapas. "carto-positron" baixa o mapa-base da internet; sem internet
# use ELEICOES_MAP_STYLE=white-bg (só os polígonos, sem ruas).
import os as _os
MAP_STYLE = _os.environ.get("ELEICOES_MAP_STYLE", "carto-positron")

# ---------------------------------------------------------------------------
# Pacote público da base real (release do GitHub; ver dados_publicos.py)
# ---------------------------------------------------------------------------
DADOS_TAG = "dados-real-2026-11-06"
DADOS_URL = _os.environ.get(
    "ELEICOES_DADOS_URL",
    f"https://github.com/douglasbenhurh/eleicoes2026-viradas/releases/download/{DADOS_TAG}/dados_real.zip")
# SHA-256 do dados_real.zip publicado; o download é recusado se não conferir
DADOS_SHA256 = _os.environ.get(
    "ELEICOES_DADOS_SHA256", "25a568856dd6b4a6664350716fbec0f30dfa99e25646e90a64445f70e988c362")
