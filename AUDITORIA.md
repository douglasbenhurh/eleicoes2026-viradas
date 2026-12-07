# Auditoria do código da fase 1 e correções da fase 2

Inspeção feita em `pipeline.py`, `extract.py`, `transform.py`, `geo.py`, `app.py`,
`requirements.txt` e nos Parquets gerados pela fase 1.

## O que já funcionava

- Download com cache e arquivo `.part`; leitura do CSV de dentro do ZIP em chunks.
- Chave da urna com zeros à esquerda (sem colisões).
- Agregação municipal recalculando percentuais sobre as somas.
- Dashboard com mapa divergente e filtros por UF, porte e abstenção.

## Problemas encontrados e correção aplicada

| # | Problema na fase 1 | Risco | Correção na fase 2 |
|---|---|---|---|
| 1 | Cada chunk era pré-agregado por seção antes de ser guardado | Linhas duplicadas desapareciam na soma, sem aviso | Linhas brutas filtradas vão para um *staging* em Parquet; duplicatas exatas são contadas e removidas; chaves repetidas com valores diferentes são marcadas (`F_DETALHE_CONFLITANTE`, `F_VOTAVEL_REPETIDO`) |
| 2 | O detalhe por seção era somado por chave sem checar repetição | Aptos e abstenções poderiam dobrar em silêncio | Mesmo tratamento do item 1, conferido pela reconciliação com o arquivo oficial munzona |
| 3 | O cruzamento usava *inner join* | Seções presentes em um só turno sumiam; os totais municipais deixavam de bater com os oficiais | *Full outer join* com `STATUS_PAREAMENTO` (PAREADA, SO_1T, SO_2T) e diagnóstico (seção agregada, criada, ausente do cadastro); agregações somam todas as seções de cada turno |
| 4 | Candidatos eliminados ficavam juntos em `OUTROS`; código 97 (anulado em separado) somado aos nulos | Impossível analisar a origem por candidato | Uma coluna por eliminado (`C<nº>_1`); brancos, nulos e anulados separados |
| 5 | Códigos 13/22/95/96/97 presumidos | Troca de número ou de layout passaria sem aviso | Categoria definida pelo nome do votável no arquivo; o nome dos finalistas é conferido e reprova a base se não bater |
| 6 | Nomes de colunas presumidos | Erro obscuro, ou coluna errada usada em silêncio | Auditoria do cabeçalho real com nomes alternativos aceitos e erro explícito; quando há mais de uma coluna candidata (`QT_VOTOS_NULOS` × `QT_TOTAL_VOTOS_NULOS`), os próprios dados mostram qual é a equivalente |
| 7 | Nenhuma reconciliação com totais oficiais | Erros de agregação passariam despercebidos | Reconciliação por turno, município e zona contra `votacao_candidato_munzona` e `detalhe_votacao_munzona`; diferença nacional diferente de zero reprova |
| 8 | Nenhuma validação contra o arquivo bruto | — | Releitura independente de cerca de 350 seções com o módulo `csv` (sem pandas/DuckDB), comparando valor a valor |
| 9 | Dados reais e demo no mesmo diretório | Dado sintético poderia ser lido como real | `data/real/` e `data/demo/` separados; o modo real recusa ZIPs `DEMO_` e reprova conteúdo com marcador DEMO; o painel mostra uma faixa em toda página no modo demo |
| 10 | "Virada" contava empate → Lula como virada e misturava casos | Classificação ambígua | `INVERSAO` explícita (Flávio → Lula, Empate → Lula, …) |
| 11 | Percentuais com um só denominador e sem rótulo | Comparações enganosas | Prefixos `PA_` (aptos), `PC_` (comparecimento) e `PV_` (válidos) em todas as colunas |
| 12 | Sem o arquivo de detalhe, a abstenção virava NaN sem marcação | Lacuna invisível | `F_SEM_DETALHE`/`F_SEM_VOTOS` e verificação no relatório |
| 13 | Observação do TSE sobre os 39 registros duplicados ignorada | Total de aptos 39 acima do efetivo | Registrada no relatório, com o efeito máximo (39 eleitores no país) e o motivo de não ser corrigível por seção |
| 14 | Mapa dependia do mapa-base da internet | Mapa em branco sem rede | `ELEICOES_MAP_STYLE=white-bg` desenha os polígonos sem mapa-base |
| 15 | Sem testes automatizados | — | 28 testes `pytest` (agregação, deduplicação, pareamento, identidade contábil, reconciliação, injeção de divergências, validação independente, separação demo/real, esquema, inferência) |

## Revisão independente da fase 2 (corrigido antes da entrega)

Um revisor separado leu o código da fase 2 e apontou 13 problemas. Todos foram corrigidos e os principais ganharam teste:

- **Alta:** candidato sem voto numa seção virava NULL (o TSE omite a linha) e a seção saía, sem aviso, das regressões e dos quintis da pergunta 7 (~14% das seções no teste em escala). Agora vale 0.
- A identidade contábil usava os votos totais do próprio arquivo de votação, então nunca podia falhar. Agora usa o comparecimento do arquivo de detalhe, e qualquer diferença aparece como "resíduo entre arquivos".
- Falha de convergência do otimizador era mascarada pela normalização. Agora é verificada, e réplicas de bootstrap que falham são descartadas e contadas.
- A "soma das estimativas por UF" omitia UFs pequenas e o DF. Agora elas são estimadas em grupo e a cobertura é informada.
- Arquivo sem coluna de cargo passou a ser erro de esquema, e quantidades vazias passaram a contar como falha.
- Valores negativos em votos, aptos, comparecimento ou abstenção reprovam a base.
- Coordenada só é aceita em par válido (o marcador −1 é descartado).
- O desempate dos quintis de tamanho ficou determinístico, e o padrão esperado da pergunta 10 usa média *leave-one-out* do município.
- A validação independente usa mapa fixo de códigos (95/96/97) e também confere cada candidato e o total de votos.
- O arquivo de TTE agora exige coluna e turno explícitos.
- Na tela: rótulos "Brasil" nas regressões, recorte da inferência explicitado, escala neutra no mapa de correlações e unidades sem líder deixaram de contar como virada.

## Primeira execução com os arquivos reais do TSE (27/10/2026)

Arquivos baixados pelo usuário em ~/Downloads e processados no próprio computador. O esquema real
confirmou os nomes de campo previstos. A execução revelou quatro problemas, todos corrigidos e
cobertos por teste:

1. **Consolidados `_BR` e `_BRASIL` no mesmo ZIP.** Ler os dois contaria tudo em dobro. A leitura
   agora prefere `_BR` (só Presidente), depois `_BRASIL`, e ignora os CSVs por UF. O macOS também
   descompacta os ZIPs sozinho; pastas descompactadas passaram a ser aceitas como origem.
2. **Candidatura sem validade oficial (nº 28, 5.246 votos no 1º turno).** Esses votos aparecem como
   nominais no arquivo por seção, mas o munzona oficial não os conta como válidos: são *nulos
   técnicos* (`QT_VOTOS_NULOS_TECNICOS`). Antes, entravam nos válidos e o candidato aparecia como
   "eliminado". Agora a categoria `NULO_TECNICO` é definida pela validade no arquivo oficial, fica
   fora dos válidos e do denominador PV, entra nos inválidos e na identidade contábil, e é
   reconciliada contra `QT_VOTOS_NULOS_TECNICOS` e `QT_TOTAL_VOTOS_NULOS`.
3. **Turno ausente no arquivo oficial era "reconciliado contra zero".** Agora o turno sem munzona
   gera uma única FALHA explícita ("sem agregado oficial") em vez de dezenas de diferenças espúrias.
4. **Coluna `ST_VOTO_EM_TRANSITO` ausente no layout 2026** gerava erro de tipo; agora vira texto nulo.

Também: a construção da base passou a usar views para as etapas que só acrescentam colunas (menos
disco e memória) e pode ser retomada de onde parou (`conectar(c, retomar=True)` +
`construir_base(..., retomar=True)`); o banco de trabalho pode ser movido com
`ELEICOES_TRABALHO_DIR`. As 41 seções que violam aptos − comparecimento = abstenções foram
identificadas: são as 41 seções não instaladas (exterior, 423 eleitores), exatamente o número
informado no munzona oficial, e o relatório agora as explica.

**Resultado: base REPROVADA, corretamente.** O arquivo `votacao_secao_2026_BR` (gerado em
06/10/2026) e os dois munzona (gerados em 25/10/2026) só contêm o 1º turno. Sem votos de Lula e
Flávio por seção no 2º turno, as perguntas 1–10 e a inferência não podem ser respondidas, e o
painel bloqueia os resultados reais.

O que ficou validado:

| Verificação (1º turno) | Base (soma das seções) | Oficial (munzona) | Diferença |
|---|---|---|---|
| Lula (13) | 53.879.538 | 53.879.538 | 0 |
| Flávio (22) | 56.104.503 | 56.104.503 | 0 |
| Demais 10 candidatos | todos | todos | 0 em todas as zonas |
| Nulos técnicos (nº 28) | 5.246 | 5.246 | 0 |
| Brancos | 2.300.798 | 2.300.798 | 0 |
| Nulos (96) | 3.669.003 | 3.669.003 | 0 |
| Aptos | 158.745.502 | 158.745.502 | 0 |
| Comparecimento | 125.275.835 | 125.275.835 | 0 |
| Abstenções | 33.469.244 | 33.469.244 | 0 |

Validação independente (módulo `csv`, 350 seções, 11.200 comparações): 0 divergências. 2º turno no
detalhe por seção: 499.248 seções, votos nominais 124.082.273, igual à soma Lula + Flávio divulgada
pelo TSE (64.256.232 + 59.826.041), mas sem a divisão por candidato.

## Segunda execução real (30/10/2026) — `votacao_secao` com os dois turnos

O usuário baixou de novo os arquivos em 27/10. O `votacao_secao_2026_BR` (gerado em 26/10) passou a
trazer o 2º turno (1.931.103 linhas); os dois munzona continuaram com geração de 25/10, só 1º turno.

Problemas encontrados e corrigidos (com teste):

1. **ZIP novo ignorado em silêncio.** Com o ZIP novo e a pasta antiga descompactada lado a lado, o
   pipeline escolhia a pasta (versão só com o 1º turno). Agora vale o mais recente, e a escolha vai
   para o log.
2. **Falta de disco/memória na agregação dos votos.** `COUNT(DISTINCT)` por seção com 5,7 milhões
   de linhas estourou os 3,4 GB de temporários disponíveis. A agregação passou a ser em dois níveis
   (seção × votável, depois seção) e um turno por vez: a base inteira sai em ~1 minuto.
   `ELEICOES_DUCKDB_THREADS` limita as threads se preciso.
3. **Seção sem votos e sem comparecimento** (43 no exterior no 2º turno: as 41 não instaladas e
   2 sem nenhum eleitor votando) aparecia como lacuna. Agora só conta como lacuna a seção COM
   comparecimento e sem votos (nenhuma). As 41 não instaladas conferem com o munzona oficial
   (41 seções, 423 eleitores).

Situação: 2º turno na base = Lula 64.256.232, Flávio 59.826.041 (iguais aos totais divulgados pelo
TSE), brancos 1.430.496, nulos 2.723.305, comparecimento 128.236.074, abstenções 30.509.005;
consistente seção a seção com o detalhe do 2º turno; validação independente sem divergência. A
base segue REPROVADA apenas porque não há munzona oficial do 2º turno para a conferência por zona.

## Terceira execução real (06/11/2026): munzona com os dois turnos, base APROVADA

O CDN do TSE passou a servir novas versões dos dois munzona em 05/11/2026 (Last-Modified
`votacao_candidato_munzona` 23:11 UTC, `detalhe_votacao_munzona` 19:44 UTC). A API CKAN não
ajuda a detectar isso: `last_modified` vem vazio e `metadata_modified` é de 07–08/10. Os
consolidados `_BR` têm DT_GERACAO 05/11/2026 (19:31:37 e 16:33:12) e NR_TURNO 1 e 2 (6.292
zonas por turno). O `transf_temporaria_secao` também foi regerado (05/11, 06:30). Os novos
arquivos foram baixados para `~/Downloads/tse_2026-11-06/`, sem tocar nos antigos.
`votacao_secao`, `detalhe_secao` e `locais_votacao` não mudaram: o ZIP local e as pastas
descompactadas conferem com o diretório central do ZIP no CDN (tamanho e CRC32 de cada membro).

Como `--origem` aceita uma pasta só, a execução usou uma pasta temporária com links simbólicos:
os três arquivos novos e, de `~/Downloads`, `votacao_secao_2026_BR.zip` (não a pasta antiga,
que só tem o 1º turno), `detalhe_votacao_secao_2026/` e `eleitorado_local_votacao_2026/`. O
relatório registra a geração de cada fonte lida.

Reconciliação do 2º turno (soma das seções × munzona oficial), diferença 0 em todas as zonas:

| Verificação (2º turno) | Base | Oficial (munzona) | Diferença |
|---|---|---|---|
| Lula (13) | 64.256.232 | 64.256.232 | 0 |
| Flávio (22) | 59.826.041 | 59.826.041 | 0 |
| Brancos | 1.430.496 | 1.430.496 | 0 |
| Nulos | 2.723.305 | 2.723.305 | 0 |
| Aptos | 158.745.502 | 158.745.502 | 0 |
| Comparecimento | 128.236.074 | 128.236.074 | 0 |
| Abstenções | 30.509.005 | 30.509.005 | 0 |

O 1º turno continua com diferença 0 contra os munzona novos, e a validação independente
(350 seções, 11.200 comparações) não tem divergências. Status: **APROVADO**, sem FALHA nem
RESSALVA. Os totais do 2º turno também foram somados direto dos CSVs `_BR` com o módulo `csv`,
fora do pipeline, e dão os mesmos números.

O TTE novo difere do anterior em 375 linhas (193 do 1º turno e 182 do 2º), todas nas zonas
20 e 83 de Santarém (PA). O total de eleitores é o mesmo. Efeito no relatório: as seções com
diferença de aptos igual ao saldo de TTE passaram de 8.963 para 8.960 (item informativo).

Observações da execução:

- Com o limite padrão do DuckDB (1 GB), a etapa 2 parou com `OutOfMemoryException`. A
  execução completa usou `ELEICOES_DUCKDB_MEM=4GB` (máquina com 16 GB), sem mudança de código.
- O venv foi recriado em 06/11 e resolveu `duckdb>=1.1` para 2.0.0 e `streamlit>=1.50` para
  1.67.0. Essas versões revelaram dois defeitos no painel, corrigidos com teste
  (`tests/test_painel.py`):
  1. **Conexão DuckDB compartilhada entre sessões.** `_conexao` fica em `st.cache_resource`,
     ou seja, uma conexão para todas as sessões. O DuckDB 2.x recusa duas chamadas simultâneas
     na mesma conexão (`ResourceInUseException`), então duas abas abertas ao mesmo tempo
     quebravam a página. Agora `q()` usa um cursor por consulta.
  2. **Navegação desfeita pelo seletor de escopo.** No Streamlit 1.67, um selectbox com `key`
     guarda o próprio valor e ignora `index` nos reruns. O `seletor_escopo` então desfazia
     todo `ir_para` (clique em tabela ou mapa, migalhas, botões da página da seção). Na página
     "Detalhes da seção", digitar uma chave entrava em rerun sem fim, com a CPU a 100%. Agora
     o escopo `nav_*` é a fonte da verdade: o valor de cada widget é alinhado a ele antes de
     desenhar, e a escolha do usuário volta ao escopo por `on_change`.

## Publicação da base e organização de `data/` (07/12/2026)

- **Repositório público** `douglasbenhurh/eleicoes2026-viradas` (licença MIT). `data/` continua
  fora do git.
- **Pacote público da base real** (`dados_publicos.py`): `empacotar` só aceita base com auditoria
  APROVADO ou APROVADO COM RESSALVAS e leva `base/`, `analise/`, relatórios e a malha
  (34 arquivos, 214 MB, SHA-256 `25a56885…c362`). Publicado no release `dados-real-2026-11-06`.
  `baixar` recusa o pacote se o SHA-256 não conferir e recusa caminhos fora de `real/` e
  `compartilhado/`. O `app.py` chama `garantir_base()` quando não há base local (deploy).
  Testes: `tests/test_dados_publicos.py`.
- **Limpeza de `data/`** (nenhum dado analítico removido): `real/staging/trabalho.duckdb`
  (1,1 GB, recriado a cada execução, não usado pelo painel), temporários do DuckDB em
  `staging/tmp`, `data/etapa.py` (cópia parcial de `etapa_tmp.py`) e `data/real_pipeline.log`
  (log de uma execução falha em outro ambiente). `data/` foi de 1,5 GB para 448 MB.

## Limitações que permanecem

- **Tabela TSE → IBGE.** O de-para de municípios vem de uma tabela pública no GitHub
  (betafcc/Municipios-Brasileiros-TSE), não do TSE. Quem não for encontrado nela é casado por nome
  e UF via API do IBGE. Os municípios sem código aparecem no log e ficam fora do mapa, mas não
  saem das tabelas.
- **Os 39 registros de TTE** não são identificáveis por seção nos arquivos públicos.
