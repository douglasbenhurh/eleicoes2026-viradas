# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Pipeline Python + painel Streamlit que compara o 1º e o 2º turno da eleição presidencial de 2026
(Lula × Flávio Bolsonaro) **seção a seção**, com os arquivos abertos do TSE. O `README.md` explica
o uso do painel, a tabela de módulos, as convenções de colunas e as limitações metodológicas; o
`AUDITORIA.md` é o histórico datado de problemas, correções e execuções reais. Repositório git
público em GitHub (`douglasbenhurh/eleicoes2026-viradas`, branch `main`); o `AUDITORIA.md` continua
sendo o registro metodológico das mudanças. Painel público no Streamlit Community Cloud
(https://eleicoes2026-viradas.streamlit.app/, deploy automático a cada push na `main`). `data/` nunca vai para o git.

Código, identificadores, comentários e textos estão em português. Mantenha assim.

## Regras do usuário para este projeto

- Só use o venv do projeto (`source .venv/bin/activate` ou `.venv/bin/python`). Nunca `pip` do
  Python do sistema nem `--break-system-packages`.
- Não apresente números como validados se `data/real/qualidade.md` não estiver **APROVADO** ou
  **APROVADO COM RESSALVAS**. Não invente, estime nem preencha dados.
- Nenhuma divergência silenciosa: toda diferença com o oficial vira `FALHA` ou `RESSALVA` explícita
  no relatório.
- Mudar a política do gate (níveis, limiares, conferências alternativas) é decisão do usuário:
  pare e apresente as opções antes de implementar.
- Dados reais (`data/real`) e de demonstração (`data/demo`) sempre separados.
- Não apague arquivos fora de `data/` sem perguntar (inclui os ZIPs do TSE em `~/Downloads`).
- Correção de código: mudança mínima, teste novo que cubra o caso e registro em `AUDITORIA.md`
  (seção datada).

## Comandos

```bash
source .venv/bin/activate

# Base real a partir de arquivos já baixados (pasta com ZIPs e/ou pastas descompactadas)
ELEICOES_DUCKDB_MEM=4GB python pipeline.py --modo real --origem <pasta>
python pipeline.py --modo real                     # baixa do TSE para data/real/raw (com cache)
python pipeline.py --modo real --forcar-download   # ignora o cache
python pipeline.py --modo real --usar-zips-locais  # usa só data/real/raw
# outras opções: --sem-validacao (pula a releitura independente), -v

# Demonstração (dados sintéticos, isolados em data/demo)
python pipeline.py --modo demo --gerar-demo
ELEICOES_MODO=demo streamlit run app.py

streamlit run app.py                               # painel (abre a base real se existir)
ELEICOES_MAP_STYLE=white-bg streamlit run app.py   # sem internet para o mapa-base

python -m pytest -q                                # 40 testes, sem rede, em diretório temporário
python -m pytest tests/test_painel.py -q
python -m pytest "tests/test_qualidade.py::test_origem_prefere_o_mais_recente_entre_zip_e_pasta" -q

# Base pública (release do GitHub)
python dados_publicos.py empacotar   # data/dados_real.zip + .sha256 (só com auditoria aprovada)
python dados_publicos.py baixar      # baixa, confere SHA-256 e extrai em data/
```

Ao republicar a base: novo release com outra tag, e atualize `DADOS_TAG` e `DADOS_SHA256` em
`config.py` (o `app.py` baixa o pacote sozinho quando não há base local, como no deploy).

Não há linter, formatador nem typechecker configurados; a validação é o `pytest`.

Com o limite padrão do DuckDB (1 GB), a construção da base real estoura memória
(`OutOfMemoryException`); a execução de 06/11/2026 usou `ELEICOES_DUCKDB_MEM=4GB`. Outras variáveis:
`ELEICOES_DUCKDB_THREADS`, `ELEICOES_TRABALHO_DIR` (move `trabalho.duckdb` e temporários),
`ELEICOES_CHUNKSIZE` (linhas por pedaço na leitura dos CSV).

## Arquitetura

`pipeline.executar()` encadeia as etapas; cada módulo grava só em `config.caminhos(modo)`
(`data/<modo>/{raw,staging,base,analise}` + `qualidade.{json,md}`, `metadados.json`).
`data/compartilhado/` guarda a malha do IBGE e o de-para TSE→IBGE, comuns aos dois modos.

1. **Localização das fontes** (`pipeline.localizar_zips`): para cada item de `config.FONTES`,
   procura `*<nome>.zip` ou a pasta `*<nome>` em uma única pasta (`--origem` ou `raw/`). Se ZIP e
   pasta convivem, vale o de `mtime` mais recente (registrado no log). Para combinar arquivos de
   pastas diferentes, monte uma pasta de links simbólicos. `metadados.json` guarda só o nome.
2. **Staging** (`extract.preparar_staging`): `Origem` lê ZIP ou pasta; `membros_csv` escolhe um
   único conjunto de CSVs (`_BR` > `_BRASIL` > por UF) para nunca contar em dobro. Audita o
   esquema real (nomes alternativos em `extract.CAMPOS`), filtra Presidente e grava linhas brutas
   em Parquet com arquivo, membro e linha de origem (rastreio até a fonte). Staging é recriado a
   cada execução.
3. **Base** (`transform`): DuckDB em arquivo (`staging/trabalho.duckdb`) com views `stg_*`.
   `construir_base` remove duplicatas exatas (contadas), soma e marca chaves conflitantes,
   classifica votáveis pelo **nome** no arquivo (não pelo código), cria `C<número>_1` por eliminado
   e faz **FULL OUTER JOIN** entre turnos (seções de um turno só são preservadas, com diagnóstico).
   `agregar` deriva todos os níveis (local, zona, município, UF, Brasil) da base por seção,
   somando todas as seções de cada turno para bater com o oficial.
4. **Gate de qualidade** (`qualidade.gerar_relatorio`): `Relatorio.add(grupo, verificacao,
   nivel)` com `OK | RESSALVA | FALHA`; qualquer `FALHA` reprova. Inclui reconciliação com os
   agregados oficiais munzona por turno/UF/município/zona (diferença nacional ≠ 0 é `FALHA`; turno
   sem munzona é `FALHA`) e validação independente de uma amostra relida do ZIP com o módulo `csv`
   (sem pandas/DuckDB). Limiares e referências oficiais ficam em `config.py`.
5. **Geo** (`geo.py`): só centroides municipais; falha de rede não derruba o pipeline. Zonas e
   seções nunca recebem posição inventada.
6. **Análises** (`analise.py`, `inferencia.py`): rodam só se o gate não reprovar. Cada resultado
   tem uma natureza — OBSERVADO, CONTÁBIL, ASSOCIAÇÃO ou ESTIMATIVA (inferência ecológica) — e o
   painel a exibe com `painel.selo()`. Não misture as categorias ao apresentar resultados.

**Separação real/demo**: `gerar_dados_demo.py` marca `DT_GERACAO="DEMO"` e prefixo `DEMO_` nos
ZIPs; o modo real recusa esses arquivos (erro no pipeline e `FALHA` no relatório).

### Painel

`app.py` monta a navegação (`st.navigation`) e a barra lateral; `painel.py` é a infraestrutura
comum. Toda página segue o padrão: `P.cabecalho` → `P.faixa_modo_e_gate()` (interrompe a página se
REPROVADO; `qualidade.py` usa `exigir_aprovado=False`) → `P.seletor_escopo(<chave>)` →
`P.nivel_atual()`/`P.filtro_sql()` → `P.q()`, `P.agregado()`, `P.analise()`.

- **Conexão**: `_conexao` (em `st.cache_resource`, chave = `mtime` dos Parquets) é um DuckDB em
  memória com views `secoes`, `ind`, `atip`, compartilhado por todas as sessões. O DuckDB 2.x
  recusa chamadas simultâneas na mesma conexão, então `q()` usa um cursor por consulta. Não
  chame `con().execute` direto.
- **Escopo**: `st.session_state["nav_uf" | "nav_mun" | "nav_zona" | "nav_secao"]` é a fonte da
  verdade; `ir_para()` muda o escopo. No Streamlit ≥ 1.5x, selectbox com `key` ignora `index` nos
  reruns: `seletor_escopo` alinha o estado de cada widget ao `nav_*` antes de desenhar e devolve a
  escolha do usuário por `on_change`. Mudanças nesse fluxo precisam passar em `tests/test_painel.py`.
- O modo vem de `st.session_state["modo"]` (padrão `ELEICOES_MODO` ou `real`); a barra lateral
  só oferece modos cuja `base/secoes.parquet` existe.

### Testes

`tests/conftest.py`: `dados_tmp` redireciona `cfg.DATA_DIR` para um diretório temporário (os
testes nunca tocam em `data/`); `mini_tse` traz três seções com valores conhecidos (pareadas,
agregada no 2º turno, outro cargo, duplicata exata) e `montar_zips` grava ZIPs no layout do TSE.
Os testes do painel usam `streamlit.testing.v1.AppTest.from_string`.

## Fontes do TSE

- O TSE republica arquivos na mesma URL (aconteceu com munzona e com a transferência temporária).
  O `last_modified` do CKAN vem vazio: para saber se há versão nova, use `HEAD` no CDN
  (`Last-Modified`, `Content-Length`). Antes de processar, confira `DT_GERACAO` e `NR_TURNO` dentro
  do CSV `_BR`.
- Base real atual (APROVADO, processada em 06/11/2026): `~/Downloads/tse_2026-11-06/` (munzona,
  detalhe munzona, transferência temporária) + `~/Downloads/votacao_secao_2026_BR.zip`,
  `~/Downloads/detalhe_votacao_secao_2026/` e `~/Downloads/eleitorado_local_votacao_2026/`.
- `etapa_tmp.py` é um utilitário antigo (uma etapa por chamada, origem fixa em
  `~/mnt/Downloads`), de um ambiente com limite de 3 min por comando. Não faz parte do fluxo normal.
