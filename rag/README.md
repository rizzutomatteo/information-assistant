# RAG di Velaria

Prima baseline sui documenti pubblici sintetici di `../assistente/documenti/`: chunking per tipo,
Qwen3-Embedding 0.6B Q8 su Ollama, PostgreSQL/pgvector con ricerca vettoriale esatta e full-text
italiano. `POST /turno` usa lo stesso contratto SSE del client della chat e della voce.
Il percorso pubblico non legge utenti o polizze emesse. Il percorso front office protetto
riceve dal backend del sito una proiezione autorizzata del gestionale, senza salvarla nell'indice.
Configurazione, isolamento dello storico e prove reali sono descritti nella
[guida della chat front office](../assistente/README.md#chat-front-office-collegata-al-gestionale-e-al-rag).

## Avvio con Docker

Dalla radice del repository:

```bash
docker compose -f rag/compose.yaml up -d --build database modelli api
docker compose -f rag/compose.yaml run --rm ingestion velaria-rag modelli
docker compose -f rag/compose.yaml run --rm ingestion velaria-rag prepara
docker compose -f rag/compose.yaml run --rm ingestion velaria-rag indicizza --solo-faq
```

L'ultimo comando attiva un indice delle sole FAQ per la prima prova. Per aggiungere tutti i
documenti, usare `indicizza` senza opzioni. Su CPU l'ingestion completa richiede tempo; i vettori
sono salvati in cache a ogni batch e un comando interrotto può essere rilanciato. La precedente
build rimane attiva fino al completamento della nuova.

```bash
docker compose -f rag/compose.yaml run --rm ingestion velaria-rag indicizza
docker compose -f rag/compose.yaml run --rm ingestion velaria-rag stato
```

Per l'elaborazione completa in background, con log e cache persistenti:

```bash
docker compose -f rag/compose.yaml --profile tools up -d indicizzazione
docker compose -f rag/compose.yaml logs -f indicizzazione
```

Si può fermare con `stop indicizzazione` e riprendere con `up -d indicizzazione`.

`indicizza --documenti 10` attiva un campione dei primi dieci documenti e di tutte le FAQ.
`indicizza --fonte casa_e_famiglia/dip_documento_informativo_precontrattuale_casa.md` seleziona
un documento specifico insieme alle FAQ; `--fonte` si può ripetere.
Ogni indicizzazione attiva **la selezione richiesta**: anche un campione sostituisce il puntatore
alla build precedente. Le vecchie build restano conservate. `prepara` produce solo artefatti.

L'API è su <http://localhost:8001/docs>. `/salute` restituisce 503 fino alla prima build attivata.
PostgreSQL e Ollama sono raggiungibili solo dalla rete interna di Compose. Il database di
sviluppo ha volume e credenziali propri: nessuna modifica al database del sito.

```bash
curl -s http://localhost:8001/retrieval \
  -H 'Content-Type: application/json' \
  -d '{"question":"Che cosa significa franchigia?","limit":5}'

curl -N http://localhost:8001/turno \
  -H 'Content-Type: application/json' \
  -d '{"messaggio":"Che cosa significa franchigia?","sessione":"prova","canale":"chat","lingua":"it"}'
```

`/retrieval` accetta `mode` (`text`, `vector`, `hybrid`), `area`, `product`, `edition`, `kind`,
`limit`. I filtri sono vincoli SQL anche nella ricerca vettoriale. Una fonte senza edizione
verificata non corrisponde al filtro di edizione. La risposta include provenienza e tempi
separati di embedding e ricerca. Lo score RRF non è una probabilità.
La domanda FAQ ha peso alto nel testo indicizzato. Il ranking testuale considera la lunghezza;
la fusione usa peso semantico 1 e testuale 0,25 (`RAG_TEXT_WEIGHT`), da rivalutare su un set più ampio.

## Chunking e metadati

Il parser legge i Markdown già anonimizzati e ricostruisce la struttura prima di applicare il
tokenizer Qwen. Non esegue OCR e non riscrive il testo con un LLM.

| Tipo | Regola |
|---|---|
| FAQ | Voce integra, con rappresentazioni domanda e domanda–risposta collegate allo stesso passaggio |
| CGA e regolamenti contrattuali | Articoli e sezioni; articoli lunghi con padre completo e sottopassaggi |
| DIP e DIP aggiuntivi | Argomento (coperture, esclusioni, limiti…) e garanzia, anche con titoli appiattiti |
| Moduli | Interi se brevi; altrimenti sezioni e paragrafi, con le introduzioni agli elenchi |
| Previdenza, KID, privacy, promozioni | Sezioni tematiche, titoli e punti numerati quando presenti |
| Tabelle | Gruppi di righe con intestazioni e note ripetute |

Budget ordinario: 1.024 token **compreso il contesto**. Una riga tabellare indivisibile può
arrivare a 3.072 token: l'eccezione è registrata in `table_overflow`. Oltre tale limite la
preparazione fallisce indicando file e riga. Le FAQ rimangono intere; Ollama rifiuta input oltre
il contesto di 4.096 token (`truncate=false`). Titoli senza testo non diventano chunk vuoti.
Gli indici sono esclusi dall'embedding e le righe escluse sono elencate nel rapporto.
Le pagine sono riferimenti alla fonte: un articolo può attraversare più pagine. I padri
completi restano salvati; l'espansione automatica ad articoli correlati è una fase successiva.

`prepara` scrive `manifest.json`, `chunks.jsonl`, `parents.jsonl` e `report.json` nel volume
`risultati`, sotto `/output/preparazioni/<hash>/`. Il percorso compare nei log. Il manifest
registra hash delle fonti e dei metadati, configurazione e revisione del tokenizer. La build
SQL aggiunge il digest reale del modello Ollama. FAQ, campioni e corpus completo hanno artefatti
distinti. La cartella può essere esportata dalla radice del repository:

```bash
docker compose -f rag/compose.yaml cp api:/output ./rag/dati
```

I suffissi `_2` e `_3` non diventano edizioni. I metadati rilevati automaticamente sono
`da_verificare`. Correzioni per percorso relativo si scrivono in `config/fonti.json`, per esempio:

```json
{
  "casa_e_famiglia/dip_documento_informativo_precontrattuale_casa.md": {
    "products": ["Casa Velaria"], "edition": "10/2026", "metadata_status": "verificato"
  }
}
```

Le FAQ con la stessa domanda conservano fonti e risposte distinte ma occupano un solo posto nei
risultati. Le due rappresentazioni di una FAQ contribuiscono con il miglior posizionamento
semantico: non raddoppiano il peso rispetto a un chunk documentale.

## Risposte

Senza chiavi il backend restituisce **estratti originali**, presentandoli come tali. Per la
sintesi, copiare `.env.example` in `.env` e configurare `RAG_LLM_KEY`, `RAG_LLM_URL`,
`RAG_LLM_MODEL`. Avviare Compose da `rag/`, oppure passare `--env-file rag/.env`.
Il provider predefinito è **Gemini**, tramite il suo endpoint compatibile con Chat Completions:
`https://generativelanguage.googleapis.com/v1beta/openai`.
Il modello predefinito della chat è `gemini-3.5-flash-lite`.
[Compatibilità ufficiale Gemini](https://ai.google.dev/gemini-api/docs/openai).

Quando una chiamata fallisce per timeout, rete o un errore temporaneo (429, 500, 502, 503 o 504),
il RAG passa a `gemini-3.1-flash-lite`. Il tentativo riusa la richiesta e la chiave. Il fallback vale
per l'interpretazione e la risposta della chat, con gli stessi controlli su citazioni e importi.
`RAG_LLM_FALLBACK_MODELS` accetta una lista di ID separati da virgole; il precedente
`RAG_LLM_FALLBACK_MODEL` rimane valido per un singolo modello. Per un endpoint diverso da
Gemini, configurare esplicitamente i modelli alternativi.

Per usare una sola chiave, compilare `GEMINI_API_KEY` in `segreti_velaria/google.txt`.
`RAG_LLM_KEY` e `RAG_LLM_MODEL` hanno priorità per la chat. Se vuoti, il RAG eredita
`GEMINI_API_KEY` e `GEMINI_MODELLO`. Impostare `RAG_LLM_MODEL=gemini-3.5-flash-lite` per usare
il modello predefinito della chat quando il back office ha un proprio `GEMINI_MODELLO`.
I segnaposto fittizi vengono ignorati e non abilitano chiamate LLM.

Dalla radice, la configurazione condivisa si passa a Compose con:

```bash
docker compose --env-file rag/.env --env-file segreti_velaria/google.txt -f rag/compose.yaml up -d --build api
```

L'ordine dei file dà precedenza alla configurazione condivisa. Compose inoltra al container
RAG solo le variabili dichiarate per quel servizio: le credenziali OAuth Gmail/Calendar non
vengono inoltrate. I file locali non entrano nell'immagine Docker. Con chiavi fittizie rimane
disponibile la modalità estrattiva; la sintesi reale va verificata dopo l'inserimento della chiave.

Verifica del passaggio a Gemini: 16 test mirati su configurazione, generazione, citazioni e
contratto API superati usando HTTP simulato; nessuna chiamata a pagamento o modifica all'indice.

La sintesi viene inviata dopo aver validato JSON, appartenenza delle citazioni e numeri in cifre
presenti nelle fonti citate. Questi controlli non verificano da soli ogni affermazione. La
soglia di similarità 0,5 è iniziale, da calibrare; la confidenza rimane bassa. Senza LLM gli
estratti restano in italiano anche nel canale inglese. La sintesi breve per voce richiede un
LLM configurato. Restano da implementare grafo completo, guardrail semantici, memoria
conversazionale e handover operativo. Il [gestionale autonomo](../gestionale/README.md) espone
le API cliente/operatore; il loro collegamento alla chat e al login del sito è da implementare.

## Collegare sito e voce

Il sito usa già il contratto di questo backend. Per collegare i due progetti Compose:

1. Nel `.env` del sito impostare `ASSISTENTE_API_URL=http://rag-api:8001` e avviarlo da
   `assistente/` con il suo Compose standard.
2. Dalla radice avviare l'API anche sulla rete del sito:

   ```bash
   docker compose -f rag/compose.yaml -f rag/compose.sito.yaml up -d api
   ```

L'overlay usa la rete `assistente_default`. Se cambia il nome progetto, aggiornare la rete
esterna. Sulla VPS l'API può ascoltare sulla porta locale 8001: il cambio dalla finta API va
eseguito separatamente, liberando prima la porta. Nessun deploy sulla VPS viene eseguito da
questa configurazione di sviluppo.

## Riusare PostgreSQL

L'istanza esistente deve avere pgvector installato per la sua versione di PostgreSQL. Creare
un database e un ruolo dedicati alla KB, abilitare `vector` con un amministratore e impostare
`RAG_DATABASE`. Il ruolo deve poter creare schema e tabelle `kb`, senza accesso ai dati personali.
Con un database esterno avviare `modelli`, quindi `api` con `up -d --no-deps api`; usare
`run --rm --no-deps ingestion …` per i comandi. Non occorre avviare il database di sviluppo.
La migrazione dell'immagine PostgreSQL e del volume del sito è un'operazione separata.

## Verifica

```bash
docker compose -f rag/compose.yaml run --rm --no-deps \
  -e RAG_TEST_DATABASE=postgresql://rag:rag@database:5432/rag ingestion pytest -q
docker compose -f rag/compose.yaml run --rm --no-deps ingestion ruff check --no-cache src tests
docker compose -f rag/compose.yaml run --rm ingestion velaria-rag valuta /app/config/valutazione.jsonl
```

I test SQL creano ed eliminano database temporanei dedicati. Le sei domande sono uno smoke
test di retrieval a livello di fonte, non un golden set sufficiente a calibrare confidenza
o accettare il sistema finale. Si confrontano testuale, vettoriale e ibrido.

## Benchmark sul golden set

Il comando `valuta-golden` confronta le tre modalità sui casi pubblici del golden set, controllando
anche le citazioni nei chunk. Lo split predefinito è `sviluppo` (58 casi con risposta e 10 senza
fonte). Non chiama il generatore. La guida completa descrive criteri, filtri diagnostici,
metriche, artefatti e giudizio opzionale dei contesti con Ragas:
[`evaluation/retrieval/README.md`](../evaluation/retrieval/README.md).

Dal 9 dicembre `rivaluta-golden` ricalcola le metriche su hit già salvati, riconoscendo le
intestazioni effettivamente citate nel contesto e verificate nella fonte. `confronta-ranking`
confronta pesi RRF e dimensioni del pool senza cambiare i default. Risultati e decisioni sono
nel [riepilogo della valutazione](../evaluation/retrieval/README.md#risultati).

```bash
docker compose -f rag/compose.yaml build valutazione
docker compose -f rag/compose.yaml run --rm --no-deps valutazione
docker compose -f rag/compose.yaml cp api:/output/evaluation ./evaluation/runs
```

Riferimenti: [pgvector](https://github.com/pgvector/pgvector),
[Qwen3](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B),
[modello Ollama Q8](https://ollama.com/library/qwen3-embedding:0.6b).
