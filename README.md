# Eleições 2026 — comparação 1º × 2º turno por seção eleitoral (Presidente)

Pipeline Python + dashboard Streamlit que baixa os arquivos oficiais do TSE e audita sua
integridade. A partir deles, monta uma base comparável **seção a seção** e investiga onde e como a
votação mudou entre os turnos. Em todo o painel, dados observados, decomposições contábeis,
associações estatísticas e estimativas de modelo aparecem separados.

Fontes: [Resultados 2026](https://dadosabertos.tse.jus.br/dataset/resultados-2026) e
[Eleitorado 2026](https://dadosabertos.tse.jus.br/dataset/eleitorado-2026) — Portal de Dados Abertos do TSE.

## Só quero abrir o painel

A base real já processada (auditoria **APROVADO**, 06/11/2026) está publicada no release
[`dados-real-2026-11-06`](https://github.com/douglasbenhurh/eleicoes2026-viradas/releases/tag/dados-real-2026-11-06)
(`dados_real.zip`, ~214 MB, com `.sha256`). Sem base local, o `streamlit run app.py` baixa esse
pacote sozinho na primeira vez, confere o SHA-256 e extrai em `data/`. Para baixar à mão:
`python dados_publicos.py baixar`. O pacote traz `base/`, `analise/`, o relatório de qualidade e
a malha municipal; não traz os ZIPs do TSE, o *staging* nem o banco de trabalho.

## Passo a passo

1. Instale as dependências (Python 3.10+):

   ```bash
   python -m venv .venv
   source .venv/bin/activate          # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   ```

2. Rode o pipeline com os dados reais. Na primeira vez ele baixa cerca de 1–2 GB do TSE; nas
   seguintes, usa o cache.

   ```bash
   python pipeline.py --modo real
   ```

   Se o TSE publicar uma versão nova dos arquivos (ex.: com o 2º turno), rode
   `python pipeline.py --modo real --forcar-download`. Se você já baixou os ZIPs pelo navegador,
   coloque-os em `data/real/raw/` e rode `python pipeline.py --modo real --usar-zips-locais`, ou
   aponte direto para a pasta de downloads (ZIPs ou pastas já descompactadas pelo macOS):
   `python pipeline.py --modo real --origem ~/Downloads`.

   Máquina com pouca memória ou disco: `ELEICOES_DUCKDB_MEM=2GB` limita a RAM do DuckDB, e
   `ELEICOES_TRABALHO_DIR=/outro/disco` move o banco de trabalho e os temporários.

3. Leia o relatório de qualidade em `data/real/qualidade.md`. Os status possíveis são:
   - **APROVADO** — tudo confere.
   - **APROVADO COM RESSALVAS** — as ressalvas aparecem no painel.
   - **REPROVADO** — o painel mostra só a auditoria, e as análises não são executadas.

4. Abra o painel:

   ```bash
   streamlit run app.py
   ```

   Sem internet para o mapa-base, use `ELEICOES_MAP_STYLE=white-bg streamlit run app.py`.

5. Rode os testes:

   ```bash
   python -m pytest tests -q
   ```

### Modo de demonstração (dados sintéticos)

```bash
python pipeline.py --modo demo --gerar-demo
ELEICOES_MODO=demo streamlit run app.py
```

Os dados de demonstração ficam isolados em `data/demo/`. Toda página mostra a faixa
"DADOS SINTÉTICOS", e o modo real recusa esses arquivos.

## Como usar o painel

O escopo **Brasil → Estado → Município → Zona → Seção** vale para todas as páginas. A barra
lateral mostra onde você está e tem botões para voltar. Clicar em uma linha de tabela ou em um
município no mapa desce um nível.

| Página | Para quê |
|---|---|
| Panorama | Totais dos dois turnos, margem, comparecimento, brancos e nulos; tabela do nível seguinte |
| Mapa territorial | Crescimento de Lula ou de Flávio, mudança de margem, de comparecimento ou de brancos/nulos (em votos ou p.p.). Ao clicar num município aparecem as zonas, os locais de votação (coordenadas oficiais do cadastro do TSE, quando houver) e as seções |
| Perguntas 1–10 | Respostas numéricas às perguntas da investigação no escopo atual |
| Análise das seções | Tabela pesquisável com os dois turnos lado a lado, filtros, ordenação e exportação CSV |
| Viradas e margem | Rankings de seção, local, zona, município e UF por impacto absoluto, proporcional ou padronizado no porte, com eleitorado mínimo; inversões de liderança |
| Origem potencial dos votos | A: equação contábil exata. B: correlações e regressões com controles. C: estimativas de migração por inferência ecológica, com intervalos, limites e sensibilidade |
| Padrões atípicos | Seções cuja mudança destoa do esperado para o perfil e o município, com fatores possíveis |
| Detalhes da seção | Todos os números da seção nos dois turnos, os cálculos, a contribuição para a margem e a referência ao arquivo e à linha de origem |
| Qualidade dos dados | Relatório completo da auditoria |

## Estrutura

| Arquivo | Papel |
|---|---|
| `config.py` | URLs, limiares de qualidade, caminhos separados por modo |
| `extract.py` | Download, auditoria do esquema real e *staging* das linhas brutas em Parquet (com arquivo e linha de origem) |
| `transform.py` | Base por seção em DuckDB (*full outer join*, deduplicação, métricas, agregações) |
| `qualidade.py` | Verificações, reconciliação com os arquivos munzona, validação independente e relatório |
| `analise.py` | Perguntas 1–10, contabilidade, associações e atipicidade |
| `inferencia.py` | Inferência ecológica (Goodman com restrições, bootstrap por município, limites de Duncan–Davis) |
| `geo.py` | Tabela TSE → IBGE, malha municipal e centroides |
| `pipeline.py` | Orquestração |
| `app.py`, `painel.py`, `paginas/` | Dashboard |
| `gerar_dados_demo.py` | Dados sintéticos no layout do TSE, só para testes |
| `dados_publicos.py` | Empacota a base real para o release público e a baixa com conferência de SHA-256 |
| `tests/` | Testes automatizados |
| `AUDITORIA.md` | Problemas da fase 1 e correções |

Saídas, em `data/<modo>/`:
- `base/secoes.parquet` — uma linha por seção, inclusive as que aparecem em um só turno.
- `base/agregado_{brasil,uf,municipio,zona,local}.parquet` — derivados da base por seção.
- `analise/*.parquet` e `analise/resumo.json` — resultados das investigações.
- `qualidade.{json,md}` e `auditoria_esquema.json`.

Organização de `data/` (fora do git):
- `compartilhado/` — malha do IBGE e de-para TSE→IBGE, comuns aos dois modos.
- `<modo>/raw/` — ZIPs do TSE, quando baixados pelo pipeline (vazio se a origem foi `--origem`).
- `<modo>/staging/*.parquet` — linhas brutas filtradas, com arquivo e linha de origem.
- `<modo>/staging/trabalho.duckdb` — banco de trabalho do pipeline. Descartável: é apagado e
  recriado a cada execução, e o painel não o usa.
- `dados_real.zip` (+ `.sha256`) — pacote público gerado por `python dados_publicos.py empacotar`.

## Convenções

- Sufixo `_1` = 1º turno, `_2` = 2º turno; `D_` = diferença (2º − 1º).
- Denominadores explícitos: `PA_` = % dos aptos, `PC_` = % do comparecimento, `PV_` = % dos votos válidos.
- `CONTRIB_MARGEM` = (Lula − Flávio no 2º) − (Lula − Flávio no 1º). Turno ausente conta como zero,
  então a soma de todas as seções é exatamente a mudança nacional da margem.
- `ESTAVEL` = seção pareada, sem inconsistência e com variação de aptos ≤ 2%. É a base das
  análises estatísticas.

## Limitações metodológicas

- **Saldos não são transferências.** A identidade contábil mostra quanto cada categoria variou.
  Ela não mostra quem votou em quem.
- **Inferência ecológica.** Supõe a mesma matriz de transição em todas as seções do recorte; se
  o comportamento varia com o perfil do local, o resultado é viesado (há um teste que demonstra
  isso). Os limites de Duncan–Davis mostram o que os dados determinam sem modelo; quando vão de
  0 a 1, o número pontual depende só do modelo.
- **Associações não são causais.** As variáveis de mudança (Δ abstenção, Δ brancos/nulos)
  acontecem ao mesmo tempo que o voto nos candidatos.
- **Atípico não é irregular.** É só um desvio estatístico do padrão local, e com centenas de
  milhares de seções alguns extremos são esperados.
- **Seções agregadas ou criadas em um só turno** ficam fora das comparações seção a seção, mas
  entram em todos os totais. Seu peso aparece na aba de contabilidade.
- **39 registros de transferência temporária** duplicados (observação oficial do TSE) não são
  localizáveis por seção.
- **Coordenadas** existem só para locais de votação, vindas do cadastro do TSE, quando presentes.
  Nenhuma posição de seção é inventada.

## Licença

Código sob a licença [MIT](LICENSE). Os dados são do TSE (Portal de Dados Abertos).
