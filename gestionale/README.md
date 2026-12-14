# Gestionale assicurativo simulato

Servizio indipendente in FastAPI e PostgreSQL, con API JSON di lettura per clienti e operatori. Usa i
clienti fittizi del golden set: **6 clienti, 9 polizze, 26 garanzie, 26 rate e 3 sinistri**.
Il sito può già leggerne le polizze in “I miei prodotti”; il collegamento al contesto LLM è
ancora da implementare. [Portale clienti: avvio e test](../assistente/README.md#portale-clienti-collegato-al-gestionale).

## Decisioni concordate

- Database `gestionale_demo` e ruoli dedicati sulla PostgreSQL esistente.
- Accessi di prova dei sei clienti e associazione agli account del sito, gestita dal backend.
- Ruolo applicativo **operatore**, il “super user”: consulta tutti i clienti e le loro polizze.
- Avvio autonomo opzionale, utile per i test.
- Fotografia dei dati al **24 novembre 2026**, come nel golden set. Stati e scadenze non
  vengono ricalcolati sul giorno di esecuzione. La scadenza degli accessi usa l'orologio reale.

Il ruolo `gestionale_owner` crea lo schema, importa il seed e abilita gli operatori.
`gestionale_api` ha lettura sui dati di business e può soltanto aggiungere eventi al registro
`audit_operatori`: non può modificare polizze, assegnarsi privilegi o cancellare il registro.
Il container API non riceve la password del proprietario o dell'amministratore.
Riutilizzare l'istanza PostgreSQL permette di condividere il processo e la memoria: dati,
database e permessi restano distinti da quelli del RAG. Il gestionale non usa pgvector.

## Prova rapida del servizio configurato

Dalla radice del repository:

```bash
python3 gestionale/scripts/prova.py cli-01
python3 gestionale/scripts/prova.py cli-01 --polizza VA-2025-001101
python3 gestionale/scripts/prova.py cli-01 --polizza VA-2025-001101 --sezione rate
python3 gestionale/scripts/prova.py cli-01 --polizza VA-2025-001101 --sezione sinistri
python3 gestionale/scripts/prova.py cli-02

# Controllo di isolamento: restituisce HTTP 404, risultato atteso.
python3 gestionale/scripts/prova.py cli-02 --polizza VA-2025-001101
```

Lo script ottiene un token demo tramite il comando locale e chiama le API; non stampa il
token. Usa Python standard e Docker. Tutte le richieste sono GET, **senza body**.
Il cliente 1 ha una polizza auto; il cliente 2 ne ha tre, tra cui scegliere.

Documentazione interattiva: <http://127.0.0.1:8004/docs>. Per usarla, ottenere un token:

```bash
docker compose -f gestionale/compose.yaml -f gestionale/compose.shared.yaml run --rm --no-deps -T tools velaria-gestionale token cli-01
```

In **Authorize**, incollare il token e poi usare **Try it out**. L'accesso dura 15 minuti;
si può rigenerare. Sono disponibili `cli-01` … `cli-06`.

## Prova come operatore

L'operatore demo `op-01` consulta tutti i sei clienti. Si usa il medesimo script:

```bash
# Elenco clienti e ricerca per ID, nome oppure numero di polizza
python3 gestionale/scripts/prova.py --operatore op-01
python3 gestionale/scripts/prova.py --operatore op-01 --cerca VA-2025-001101

# Polizze del cliente selezionato
python3 gestionale/scripts/prova.py cli-02 --operatore op-01

# Polizza e rate del cliente 1
python3 gestionale/scripts/prova.py cli-01 --operatore op-01 --polizza VA-2025-001101
python3 gestionale/scripts/prova.py cli-01 --operatore op-01 --polizza VA-2025-001101 --sezione rate
```

Per usare Swagger, generare il token con `token-operatore`:

```bash
docker compose -f gestionale/compose.yaml -f gestionale/compose.shared.yaml run --rm --no-deps -T tools velaria-gestionale token-operatore op-01
```

In `/docs`, rimuovere l'accesso precedente con **Authorize → Logout** e inserire il token
operatore. Usare quindi gli endpoint del gruppo **operatore**, a partire da `GET /v1/clienti`.
Un token cliente riceve `403` su questi endpoint. L'operatore sceglie il cliente nel percorso;
`/v1/me` rimane il percorso riservato ai clienti.

## Contratto HTTP

| Endpoint | Contenuto |
|---|---|
| `GET /salute` | Disponibilità del database e data del dataset |
| `GET /v1/me/polizze` | Numero, prodotto, edizione, stato, date e oggetto mascherato |
| `GET /v1/me/polizze/{numero}` | Garanzie, massimali, franchigie, premio e dettagli contrattuali |
| `GET /v1/me/polizze/{numero}/rate` | Importi, scadenze e stato delle rate |
| `GET /v1/me/polizze/{numero}/sinistri` | Sinistri, stato, referente e informazioni per il cliente |
| `GET /v1/clienti` | Ricerca e elenco clienti con numero di polizze; solo operatore |
| `GET /v1/clienti/{cliente_id}/polizze` | Polizze del cliente selezionato; solo operatore |
| `GET /v1/clienti/{cliente_id}/polizze/{numero}` | Dettaglio della sua polizza; solo operatore |
| `GET /v1/clienti/{cliente_id}/polizze/{numero}/rate` | Rate; solo operatore |
| `GET /v1/clienti/{cliente_id}/polizze/{numero}/sinistri` | Sinistri; solo operatore |

I sinistri includono anche quelli chiusi. `?solo_aperti=true` esclude liquidati, respinti e
chiusi. Le risposte contrattuali includono `meta.data_riferimento` e `meta.versione_dati`
(SHA-256 del seed). Gli importi sono stringhe decimali con due cifre: `"633.80"`.
Le risposte operatore sulle polizze includono anche `cliente_id`, per mantenere esplicito
il cliente cui si riferiscono i dati.

La ricerca clienti accetta `q` (massimo 120 caratteri), `limite` (1–100, default 20) e `offset`
(da zero). Restituisce `clienti`, `totale`, `limite`, `offset` e metadati. I risultati contengono
ID, nome, cognome e numero di polizze; le omonimie richiedono una selezione esplicita.
`%` e `_` sono cercati come caratteri letterali. Il seed usa nomi segnaposto: per le prove
conviene cercare ID cliente o numero di polizza.

Il cliente deriva dal token verificato e dall'associazione `(issuer, subject)` nel DB.
Non viene scelto tramite un parametro inviato dall'LLM. Firma HS256, issuer, audience,
scadenza, inizio validità e scope `polizze:read` sono verificati. Il servizio non espone
un endpoint pubblico che generi accessi demo.

Il token operatore ha `role=operatore` e scope `polizze:read:any`. Serve inoltre un'abilitazione
attiva nella tabella `operatori` per lo stesso `(issuer, subject)`: aggiungere un ruolo nel
prompt, nell'header o in un token non abilitato non concede accesso. I vecchi token senza
`role` valgono soltanto come cliente. La disabilitazione di un operatore blocca subito
anche i token già emessi.

| Esito | Significato |
|---|---|
| `401` | Accesso assente, scaduto, non valido o modalità demo disabilitata |
| `403` | Ruolo/scope mancanti, cliente non associato o operatore non abilitato |
| `404` | Stesso messaggio per polizza inesistente e polizza di un altro cliente |
| `422` | Parametri di ricerca o paginazione non validi |
| `503` | Database/registro non disponibile o seed non caricato |

Le proiezioni consentono soltanto i campi previsti: targhe mascherate con ultime tre
posizioni visibili, IBAN e carte ridotti alle ultime quattro, indirizzi mascherati.
Note interne e riserve dei sinistri sono escluse. Le risposte usano `Cache-Control: no-store`
e il server non registra gli URL delle richieste negli access log.
Le stesse proiezioni si applicano all'operatore: ha accesso a tutti i clienti, con i campi
previsti per l'assistente. Anche l'operatore riceve `404` se il numero di polizza non
appartiene al cliente selezionato; una ricerca di polizze su un cliente inesistente
restituisce `404`, un cliente senza polizze restituisce `[]`.

Le consultazioni operatore autorizzate con esito `200` e `404` vengono registrate con data
reale, identità verificata, operazione, cliente/polizza ed esito. Token e testo della ricerca
non sono memorizzati nel registro. Se il registro non è scrivibile, le API operatore
restituiscono `503` senza consegnare i dati richiesti.

L'edizione assente resta `null`: non viene dedotta dalle date. I riferimenti ai documenti
RAG sono inizialmente `{"stato":"da_associare","source_ids":[]}`. La tabella
`fonti_polizza` permette associazioni esplicite a `source_id` reali del RAG; non vengono
generate corrispondenze soltanto perché due documenti hanno nomi simili.

## Installazione sull'istanza esistente

I comandi partono dalla radice del repository. Il primo genera `.env` con password casuali
e permessi `0600`; rifiuta di sovrascrivere un file esistente. `.env` è escluso da Git e Docker.

```bash
python3 gestionale/scripts/init_env.py
docker compose -f gestionale/compose.yaml -f gestionale/compose.shared.yaml build api
```

Per gli accessi di prova concordati, impostare `GESTIONALE_DEMO_AUTH=true` in
`gestionale/.env`. Il generatore lascia inizialmente la modalità disabilitata.
L'overlay usa la rete `velaria-rag_default` e il server `database:5432` già avviato.
Per un'altra istanza, configurare le due DSN e la rete in `.env`.

```bash
# Credenziali della sola installazione locale di sviluppo del RAG.
# Crea esclusivamente il nuovo database gestionale_* e i suoi ruoli.
docker compose -f gestionale/compose.yaml -f gestionale/compose.shared.yaml run --rm --no-deps -e GESTIONALE_ADMIN_DATABASE=postgresql://rag:rag@database:5432/postgres tools velaria-gestionale provision
docker compose -f gestionale/compose.yaml -f gestionale/compose.shared.yaml run --rm --no-deps tools velaria-gestionale seed /seed/clienti_fittizi.json
docker compose -f gestionale/compose.yaml -f gestionale/compose.shared.yaml run --rm --no-deps tools velaria-gestionale crea-operatore op-01 --nome "Operatore demo"
docker compose -f gestionale/compose.yaml -f gestionale/compose.shared.yaml up -d --no-build --wait api
```

`provision` è ripetibile, non cambia password esistenti e rifiuta database con proprietario
diverso o ruoli privilegiati. Il seed è transazionale e ripetibile con lo stesso file;
un file diverso richiede `seed ... --replace`, che sostituisce **soltanto i dati del gestionale**.
L'API non esegue migrazioni o importazioni all'avvio.
Per aggiornare un'installazione v0.1, ricostruire l'immagine, ripetere `provision`, creare
l'operatore e riavviare solo `api`. La migrazione 2 aggiunge operatori e registro mantenendo
intatti schema 1, seed e associazioni cliente. Non richiede `seed --replace`.

## Gestire gli operatori e consultare il registro

I comandi di abilitazione usano le credenziali del proprietario disponibili soltanto nel
servizio locale `tools`:

```bash
docker compose -f gestionale/compose.yaml -f gestionale/compose.shared.yaml run --rm --no-deps tools velaria-gestionale operatori
docker compose -f gestionale/compose.yaml -f gestionale/compose.shared.yaml run --rm --no-deps tools velaria-gestionale disabilita-operatore op-01
docker compose -f gestionale/compose.yaml -f gestionale/compose.shared.yaml run --rm --no-deps tools velaria-gestionale abilita-operatore op-01
docker compose -f gestionale/compose.yaml -f gestionale/compose.shared.yaml run --rm --no-deps tools velaria-gestionale audit --limite 20
```

`crea-operatore` è ripetibile e non riabilita implicitamente un account disabilitato.
La sostituzione del seed conserva operatori e registro delle consultazioni.

```bash
docker compose -f gestionale/compose.yaml -f gestionale/compose.shared.yaml run --rm --no-deps tools velaria-gestionale status
docker compose -f gestionale/compose.yaml -f gestionale/compose.shared.yaml stop api
```

## Test e avvio autonomo

Test sull'istanza esistente: creano un database e due ruoli con suffisso casuale, rimossi
a fine sessione. Non modificano il database `gestionale_demo`.

```bash
docker compose -f gestionale/compose.yaml -f gestionale/compose.shared.yaml build test
docker compose -f gestionale/compose.yaml -f gestionale/compose.shared.yaml run --rm --no-deps -e GESTIONALE_TEST_ADMIN_DATABASE=postgresql://rag:rag@database:5432/postgres test
```

Senza DSN amministrativa i test PostgreSQL/API vengono segnalati come saltati; non è una
verifica completa. I test unitari su dataset e token funzionano anche senza PostgreSQL.
La suite verifica isolamento tra clienti, ruolo e revoca degli operatori, mascheramento,
permessi SQL, audit, seed ripetibile e aggiornamento dal vecchio schema senza perdita di dati.
Verifica del **12 dicembre 2026: 57 test passati**. I report generati rimangono in
`evaluation/runs/`, esclusa da Git; i resoconti storici sono in `evaluation/runs/archive/`.

Per provare una nuova PostgreSQL isolata senza dipendere dal RAG:

```bash
python3 gestionale/scripts/init_env.py --host postgres --output gestionale/.env.standalone.local
docker compose --env-file gestionale/.env.standalone.local -p velaria-gestionale-test -f gestionale/compose.yaml -f gestionale/compose.standalone.yaml up -d --wait postgres
docker compose --env-file gestionale/.env.standalone.local -p velaria-gestionale-test -f gestionale/compose.yaml -f gestionale/compose.standalone.yaml run --rm --no-deps test
```

Per usare anche l'API autonoma, eseguire `tools velaria-gestionale provision`, poi
`tools velaria-gestionale seed /seed/clienti_fittizi.json` e `up -d --wait api` con gli stessi
file e progetto. Abilitare prima `GESTIONALE_DEMO_AUTH` e scegliere una porta diversa se la
8004 è occupata. Lo script di prova accetta `--standalone`, `--env-file`, `--progetto` e `--porta`.
Per gli accessi operatore, eseguire anche `tools velaria-gestionale crea-operatore op-01
--nome "Operatore demo"` con gli stessi file e progetto.
L'immagine PostgreSQL è quella già usata dal progetto; l'API non contiene modelli ML.

## Struttura e prossimo blocco supervisionato

`schema.sql` separa clienti, identità, polizze, garanzie, rate, sinistri e fonti documentali.
`models.py` valida il dataset originale; `seed.py` lo importa senza cambiare edizioni, stati
o date. `database.py` filtra ogni lettura per proprietario e usa query parametrizzate;
`projections.py` prepara i campi esponibili. Il contratto è disponibile in `/openapi.json`.
`migrations/002_operatori.sql` aggiunge abilitazioni e registro; `auth.py` verifica ruolo
e scope, mentre le abilitazioni e la revoca sono controllate sul database a ogni richiesta.

Il modulo prodotti usa già `assistente/gestionale.py`: dall'associazione persistente dell'account
il backend genera un JWT cliente di due minuti, legge `/v1/me/polizze` e i relativi dettagli.
Il browser non riceve il JWT né può scegliere il cliente. Il database `assistente_demo` mantiene
account e associazioni separati dai dati assicurativi; nessuna modifica alle API del gestionale.
Account non associato, elenco vuoto e API indisponibile sono gestiti come casi distinti.

Il futuro collegamento al contesto dell'assistente seguirà questo percorso:

```mermaid
flowchart LR
    S[Cliente autenticato sul sito] --> B[Backend / futuro policy server]
    O[Operatore autenticato sul sito] --> B
    B --> A[API gestionale]
    A --> D[(PostgreSQL: gestionale_demo)]
    A --> J[Dati JSON del cliente]
    J --> C[Composizione del contesto]
    R[Retrieval: chunk e glossario] --> C
    C --> L[LLM]
```

Da revisionare nel prossimo blocco: campi necessari al modello, associazioni fra polizze ed
edizioni dei documenti, autenticazione del back office e adattatore per le
chiamate agli strumenti. I dati personali restano interrogati dal gestionale: non vengono
aggiunti alla knowledge base documentale.
