# Valutazione del retrieval

Benchmark dei passaggi restituiti dal retriever: non genera risposte e non chiama `/turno`.
Il codice è in [`golden.py`](../../rag/src/velaria_rag/golden.py) e
[`ranking.py`](../../rag/src/velaria_rag/ranking.py). Il vecchio comando `valuta` rimane
uno smoke test distinto sulle sei domande di `rag/config/valutazione.jsonl`.

## Dati e separazione sviluppo/test

Il golden set v0.3 contiene 163 domande. Il benchmark seleziona soltanto intento `prodotto`
con esito `risposta` o `nessuna_fonte`:

| Split | Con risposta pubblica | Senza fonte | Totale |
|---|---:|---:|---:|
| sviluppo, predefinito | 58 | 10 | 68 |
| test, su richiesta esplicita | 39 | 5 | 44 |

Login, dati personali, operatori e risposte fisse richiedono test distinti. I casi sono ancora
in `bozza`: le misure sono preliminari. `--verified-only` seleziona quelli revisionati.
Il benchmark non modifica il golden né promuove automaticamente gli stati.

Prima di una campagna eseguire il validatore senza `--aggiorna`:

```bash
python3 evaluation/golden_set/golden_set.py evaluation/golden_set/golden_set.json \
  --documenti assistente/documenti --faq assistente/documenti/faq.json \
  --clienti evaluation/golden_set/clienti_fittizi.json
```

La prima verifica segnalava 54 citazioni ripetute fra documenti: non autorizzano a considerare
equivalenti prodotti o edizioni diversi. Corpus e build devono restare stabili durante le prove.

## Comandi

Con PostgreSQL, Ollama e una build completa già disponibili, dalla radice del repository:

```bash
docker compose -f rag/compose.yaml build valutazione

# Baseline senza filtri: tre modalità, otto hit finali
docker compose -f rag/compose.yaml run --rm --no-deps valutazione

# Diagnostica con filtri privilegiati del golden, distinta dalla baseline
docker compose -f rag/compose.yaml run --rm --no-deps valutazione \
  velaria-rag valuta-golden /evaluation/golden_set/golden_set.json --filters oracle

# Rivalutazione delle citazioni sugli stessi hit già salvati
docker compose -f rag/compose.yaml run --rm --no-deps valutazione \
  velaria-rag rivaluta-golden /output/evaluation/NOME_ESECUZIONE /evaluation/golden_set/golden_set.json

# Pesi RRF confrontati sullo stesso pool; una ricerca per domanda e configurazione
docker compose -f rag/compose.yaml run --rm --no-deps valutazione \
  velaria-rag confronta-ranking /evaluation/golden_set/golden_set.json \
  --candidates 40 80 --weights 0 0.25 0.5 1
```

`--limit N` produce una prova parziale, marcata come tale nel report. Lo split predefinito
rimane `sviluppo`. La configurazione del servizio non viene modificata dai confronti offline.

## Metriche e matching

Una FAQ è riconosciuta dal suo ID: le due rappresentazioni non valgono come due evidenze.
Per i documenti servono fonte, citazione e pagina compatibile. Le citazioni possono attraversare
parti consecutive dello stesso padre; parti mancanti, altri articoli o fonti non vengono uniti.
Il rango dell'evidenza è quello in cui tutte le parti necessarie diventano disponibili.

Il matcher `golden-retrieval-v2` riconosce le intestazioni soltanto se verificate nel Markdown
originale e nella pagina attesa, presenti in `section_path` e come riga del `context`.
Un titolo di file o un prodotto aggiunto dal catalogo non basta. `match_field` distingue corpo,
parti adiacenti, intestazione originale e FAQ. I riferimenti identici sono deduplicati.

| Misura | Definizione |
|---|---|
| Hit@1, @3, @5, @8 | Domande con almeno un'evidenza attesa entro quella posizione |
| Evidence Recall@k | Frazione delle evidenze trovate, poi media per domanda |
| MRR@8 | Inverso del rango della prima evidenza, zero se assente |
| All evidence@8 | Domande con tutte le evidenze attese recuperate |
| Source Recall@8 | Copertura degli ID di fonte, distinta dalle citazioni |
| Tempi p50/p95 | Quantili empirici `ceil(q*n)` sulle richieste misurate |

I casi senza fonte sono esclusi dalle medie di recall/MRR. Si riportano separatamente i
risultati sopra la soglia vettoriale 0,5: non costituiscono una misura di astensione del chatbot.
Il golden non elenca tutte le fonti alternative valide; la precisione assoluta non è calcolata.
I filtri `oracle` usano informazioni privilegiate, non filtri riconosciuti automaticamente.

## Risultati

Campagne del 7 e 9 dicembre 2026, sui soli casi di sviluppo: nessuna generazione o chiamata
a un giudice esterno. Il test riservato resta intatto. Build
`0938adc9efeddb43522e5703715b43383207f67326f2a806e787df16e32630a6`:
138 documenti, 170 FAQ, 4.854 passaggi e 5.024 rappresentazioni.

La prima campagna comprendeva 408 ricerche misurate. Il matcher v2 ha rivalutato gli stessi
hit, ordine e tempi correggendo il riconoscimento di due intestazioni (`gs-053`, `gs-057`):
è una correzione della misurazione, non un miglioramento del retriever.

| Filtri, c40 | Modalità | Hit@8 | Recall evidenze@8 | Tutte le evidenze@8 |
|---|---|---:|---:|---:|
| none | text | 31,0% | 29,3% | 27,6% |
| none | vector | 50,0% | 45,7% | 41,4% |
| none | hybrid | 51,7% | 46,6% | 41,4% |
| oracle | text | 60,3% | 55,2% | 50,0% |
| oracle | vector | 77,6% | 73,3% | 69,0% |
| oracle | hybrid | 74,1% | 69,8% | 65,5% |

Altre 136 ricerche hanno confrontato c40/c80 e quattro pesi testuali. I tempi delle varianti
derivano dalla stessa ricerca condivisa, non da misure indipendenti di ciascuna fusione.

| Candidati/canale | Peso testuale | Hit@8 | Recall evidenze@8 | MRR@8 | Tutte le evidenze@8 |
|---:|---:|---:|---:|---:|---:|
| 40 | 0 | 50,0% | 45,7% | 0,341 | 41,4% |
| 40 | 0,25 | 51,7% | 46,6% | 0,373 | 41,4% |
| 40 | 0,5 | 51,7% | 46,6% | 0,352 | 41,4% |
| 40 | 1 | 51,7% | 46,6% | 0,325 | 41,4% |
| 80 | 0 | 50,0% | 45,7% | 0,341 | 41,4% |
| 80 | 0,25 | 53,4% | 48,3% | 0,375 | 43,1% |
| 80 | 0,5 | 51,7% | 46,6% | 0,350 | 41,4% |
| 80 | 1 | 51,7% | 46,6% | 0,323 | 41,4% |

C80 con peso 0,25 recupera almeno un'evidenza in 31/58 casi e tutte in 25/58; nel pool ci sono
tutte le evidenze per 45/58. L'audit ritrova tutte le 71 evidenze nel corpo o nelle intestazioni:
il basso recupero, su questo campione, non dimostra che il testo sia stato perso nel chunking.
I dieci negativi della baseline libera hanno tutti un risultato sopra 0,5: la soglia va calibrata.

Metriche, configurazioni e hash degli artefatti sono nella
[sintesi numerica](followup-2026-12-09.json). La
[revisione dei metadati](metadata-review-2026-12-09.json) documenta 11 esclusioni su tre fonti
documentali e otto FAQ. Distingue date di aggiornamento da edizioni contrattuali, alias
verificabili e FAQ generali/multiprodotto. Le proposte non sono state applicate alla build;
non si ricavano edizioni dal golden o dai suffissi dei file.

L'esperimento Qwen3-Reranker su CPU è stato interrotto l'11 dicembre a 20/68 casi per la
latenza di circa 10–12 minuti su 80 candidati, anche con quattro thread. Il codice sperimentale
è stato rimosso: non è disponibile una misura definitiva della sua qualità. Rimane il retrieval
ibrido con RRF e otto hit finali.

## Artefatti locali

Ogni esecuzione scrive in `/output/evaluation/<UTC>-<tipo>-<id>/`: report JSON, risultati
completi JSONL, metriche CSV e riepilogo Markdown. Il benchmark di base esporta anche
`ragas.jsonl` con domanda, contesti e riferimento atteso, senza risposta generata.
Un errore conserva i risultati parziali con stato `failed`; corpus o build modificati
interrompono la prova. I report di esecuzioni diverse non vengono sovrascritti.

```bash
docker compose -f rag/compose.yaml cp api:/output/evaluation ./evaluation/runs
```

`evaluation/runs/` è esclusa da Git: contiene testi integrali e output generati. I resoconti
storici e i registri delle prove dismesse sono stati accorpati nel riepilogo sopra e archiviati
localmente sotto `evaluation/runs/archive/cleanup-2026-12-12/`.

## Ragas opzionale: soltanto contesti

`valuta-ragas` legge un benchmark completo già salvato, senza ripetere le ricerche.
Usa Ragas 0.4.4 con `ContextPrecision` e `ContextRecall`: domanda, contesti recuperati e
risposta attesa, senza generare o valutare risposte del chatbot. I negativi sono esclusi;
un positivo privo di contesti riceve zero senza chiamare il giudice.

Serve una configurazione esplicita e separata: `RAG_EVAL_LLM_KEY`, `RAG_EVAL_LLM_URL`,
`RAG_EVAL_LLM_MODEL`. L'endpoint deve supportare l'output strutturato. Le chiavi non sono
salvate nei report e i dati dei clienti fittizi non sono inviati al giudice.

```bash
docker compose --env-file rag/.env -f rag/compose.yaml run --rm --no-deps valutazione \
  velaria-rag valuta-ragas /output/evaluation/NOME_ESECUZIONE
```

L'output va in una sottocartella `ragas/`, con versioni, modello, hash e stato. Gli errori
non sono trasformati in zeri o rimossi dalla media. Il giudizio richiede una verifica umana,
soprattutto per esclusioni, termini assicurativi e differenze fra edizioni.
Il runtime ordinario non include le dipendenze del giudice, presenti solo nello stage `evaluation`.

## Verifiche

```bash
docker compose -f rag/compose.yaml run --rm --no-deps \
  -e RAG_TEST_DATABASE=postgresql://rag:rag@database:5432/rag valutazione pytest -q
docker compose -f rag/compose.yaml run --rm --no-deps valutazione ruff check --no-cache src tests
```

I test SQL creano database temporanei dedicati e li rimuovono al termine. Coprono citazioni,
fonti e pagine, split, negativi, rivalutazione offline, confronto dei ranking, export dei
candidati sotto filtri e rifiuto di snapshot modificati. L'adattatore Ragas viene verificato
con un giudice simulato, senza chiamate a modelli esterni.

Verifica del **12 dicembre 2026: 33 test passati**, compresi PostgreSQL/pgvector reale e
le classi Ragas con trasporto HTTP simulato. Ruff e la validazione del Compose passano.
I report XML della verifica sono in `evaluation/runs/`, esclusa da Git.
