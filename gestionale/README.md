# Gestionale assicurativo simulato

Servizio indipendente in FastAPI e PostgreSQL, con API JSON per clienti e operatori. Parte dai
clienti fittizi del golden set: **6 clienti, 9 polizze, 26 garanzie, 26 rate e 3 sinistri**.
Il sito ne legge le polizze in “I miei prodotti”; il back office usa i dati del cliente
riconosciuto dal mittente per preparare le bozze. Il chatbot del portale legge tramite `/v1/me`
i dati del solo cliente autenticato. [Chat front office: avvio e test](../assistente/README.md#chat-front-office-collegata-al-gestionale-e-al-rag).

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
La gestione usa un terzo ruolo con scritture limitate ai contatti, all'apertura dei sinistri
e all'audit. Non può modificare polizze, identità o privilegi.
Riutilizzare l'istanza PostgreSQL permette di condividere il processo e la memoria: dati,
database e permessi restano distinti da quelli del RAG. Il gestionale non usa pgvector.

## Email clienti e riconoscimento del mittente

L'anagrafica del gestionale è l'unica fonte dell'associazione fra email e cliente, per pannello
web e script Gmail. La migrazione **003_email_clienti.sql** aggiunge un indice univoco su
`lower(btrim(email))` e un controllo del formato. Nessun cliente può condividere l'email con
un altro, anche con maiuscole o spazi diversi. I duplicati reali bloccano la migrazione senza
modificare i dati; i segnaposto storici vengono convertiti in email demo univoche.

Il seed originale del golden set conserva `[EMAIL]`; durante l'importazione ogni segnaposto
diventa `<id_cliente>@clienti.velaria.example`. I dati assicurativi e il loro hash di origine
restano invariati. Le email di contatto possono essere aggiornate successivamente; ripetere
il seed senza `--replace` non sovrascrive i contatti modificati.

`POST /v1/clienti/ricerca-email`, riservato agli operatori abilitati, riceve
`{"email":"mittente@example.test"}` e restituisce `meta` e `cliente` oppure `cliente: null`.
La ricerca è esatta, senza inferenze su nomi, alias Gmail, punti o suffissi `+`.
L'email è nel body e non nel percorso URL; il registro memorizza operazione ed eventuale ID
cliente, senza registrare l'indirizzo cercato. Le risposte usano `Cache-Control: no-store`.

Per associare un indirizzo di test reale si può usare la schermata gestionale oppure, dalla radice:

```bash
docker compose --env-file gestionale/.env -f gestionale/compose.yaml -f gestionale/compose.shared.yaml run --rm tools velaria-gestionale imposta-email cli-01 --email mittente@example.test
```

Il comando usa il ruolo owner, valida e normalizza l'indirizzo e rifiuta email già assegnate.
La connessione `gestionale_api` rimane di sola lettura sui clienti; il pannello usa un ruolo
distinto con permessi limitati all'anagrafica.
L'aggiornamento non cambia identità del sito, polizze, garanzie o versioni contrattuali.

Per aggiornare un'installazione esistente, costruire l'immagine, applicare la migrazione e
ricreare soltanto l'API; non occorre reimportare il seed:

```bash
docker compose --env-file gestionale/.env -f gestionale/compose.yaml -f gestionale/compose.shared.yaml build api
docker compose --env-file gestionale/.env -f gestionale/compose.yaml -f gestionale/compose.shared.yaml run --rm --no-deps tools velaria-gestionale migrate
docker compose --env-file gestionale/.env -f gestionale/compose.yaml -f gestionale/compose.shared.yaml up -d --no-deps --wait api
```

## Schermata di gestione e permessi

La prima schermata è disponibile su <http://localhost:8005/gestionale>: elenco e ricerca paginati,
creazione e modifica dei clienti, consultazione delle polizze esistenti. Usa il login operatore
del back office. Nome, cognome ed email sono obbligatori; il telefono è facoltativo. I nuovi
codici `cli-<uuid>` sono assegnati dal backend; non si possono scegliere dal form o modificare.
La creazione non aggiunge identità né account del portale.

La migrazione `004_anagrafica.sql` aggiunge `clienti.revisione` e le azioni audit. Ogni `PUT`
richiede la revisione letta: una modifica concorrente restituisce `409`. Anche `imposta-email`
incrementa la revisione. Il seed ripetuto senza `--replace` conserva anagrafiche nuove e contatti
modificati; `--replace` resta una sostituzione esplicita dell'intero dataset demo.

Le scritture richiedono ruolo applicativo operatore, abilitazione attiva e scope `clienti:write`
oltre a `polizze:read:any`. Il back office aggiunge questo scope solo alle chiamate della pagina
gestionale. I JWT restano fra backend e il contesto LLM continua a usare letture.

`GESTIONALE_ANAGRAFICA_DATABASE` contiene la connessione del ruolo `gestionale_anagrafica`:
lettura su clienti, dataset e abilitazioni; inserimento clienti; aggiornamento dei soli campi
nome, cognome, email, telefono e revisione; inserimento audit. Non può cambiare ID, polizze,
identità o privilegi, né cancellare clienti o audit. Contatto e audit vengono salvati nella
stessa transazione: se la registrazione fallisce o l'operatore risulta revocato, il contatto
non viene modificato. Se la connessione manca, le scritture restituiscono `503`; le letture restano attive.

Per aggiornare un'installazione esistente senza ruotare le credenziali:

```bash
python3 gestionale/scripts/init_env.py --aggiungi-anagrafica
docker compose --env-file gestionale/.env -f gestionale/compose.yaml -f gestionale/compose.shared.yaml build api
docker compose --env-file gestionale/.env -f gestionale/compose.yaml -f gestionale/compose.shared.yaml run --rm --no-deps -e GESTIONALE_ADMIN_DATABASE=postgresql://rag:rag@database:5432/postgres tools velaria-gestionale provision
docker compose --env-file gestionale/.env -f gestionale/compose.yaml -f gestionale/compose.shared.yaml up -d --no-deps --wait api
python3 backoffice/avvia.py avvia
```

Il generatore, su un nuovo `.env`, include già il terzo ruolo. Su un file esistente l'opzione
aggiunge soltanto la connessione mancante e conserva le chiavi usate da sito e back office.
Per Swagger, `token-operatore op-01 --anagrafica` genera un token di prova con i due scope;
il token operatore ordinario continua a consentire solo letture.

I prossimi blocchi sono polizze con prodotto, edizione e stato, documenti versionati e gestione
degli account del sito. Anagrafica cliente e account di accesso restano distinti.

## Consultazione e apertura dei sinistri

Su <http://localhost:8005/gestionale>, selezionare un cliente e premere **Sinistri →** sulla
polizza. L'elenco mostra anche i sinistri chiusi, con date, garanzia, descrizione, referente,
motivo ed eventuale liquidazione. **Apri sinistro** richiede data evento, garanzia interessata,
descrizione, referente e telefono. L'apertura registra la segnalazione; non determina
automaticamente la copertura o l'importo di liquidazione.

`POST /v1/clienti/{cliente_id}/polizze/{numero}/sinistri` richiede un operatore attivo e gli
scope `polizze:read:any sinistri:write`. `clienti:write` non autorizza questa operazione.
Il back office firma il permesso di scrittura solo per il salvataggio esplicito dalla pagina.
Il token di prova CLI può includerlo con `token-operatore op-01 --sinistri`.

Esempio body (un nuovo UUID per ogni nuova segnalazione; lo stesso UUID per verificarne il salvataggio):

```json
{
  "id_richiesta": "4e85fe28-b465-469e-96db-98041c011b74",
  "data_evento": "2026-12-14",
  "garanzia": "RC auto",
  "descrizione": "Tamponamento denunciato dal cliente",
  "referente": "Operatore agenzia",
  "telefono_referente": "+39 0000000000"
}
```

Il backend verifica che la polizza appartenga al cliente e rifiuta date evento future.
Assegna il numero `SIN-<UUID senza trattini>`, lo stato **aperto** e la data di apertura
odierna in `Europe/Rome`. Stato, liquidazione e note interne non sono accettati nel body.
La stessa richiesta restituisce lo stesso sinistro senza duplicarlo; riutilizzare l'UUID
con altri dati restituisce `409`. L'interfaccia conserva la richiesta da verificare dopo
un errore di rete o del server, impedendo altre modifiche finché il tentativo non è risolto.

La migrazione `005_sinistri.sql` aggiunge l'azione audit `crea_sinistro` e il numero del
sinistro nel registro. Inserimento e audit sono atomici. Il ruolo SQL di scrittura può
inserire sinistri e leggerli, ma non aggiornarli o cancellarli. Per aggiornare un'installazione,
usare la sequenza **build → provision → up** indicata sopra: `provision` applica la migrazione
e aggiorna i permessi senza reimportare il seed. I dati contrattuali preesistenti restano
la fotografia del 24 novembre; le nuove segnalazioni conservano le proprie date effettive.

Le letture cliente continuano a filtrare il proprietario della polizza. Note interne e riserve
non sono esposte né nel contratto pubblico né al contesto LLM.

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
| `POST /v1/clienti/ricerca-email` | Associazione esatta email-cliente; solo operatore |
| `GET /v1/clienti/{cliente_id}` | Scheda anagrafica e revisione; solo operatore |
| `POST /v1/clienti` | Creazione anagrafica con ID assegnato dal server; scope `clienti:write` |
| `PUT /v1/clienti/{cliente_id}` | Modifica contatti con revisione obbligatoria; scope `clienti:write` |
| `GET /v1/clienti/{cliente_id}/polizze` | Polizze del cliente selezionato; solo operatore |
| `GET /v1/clienti/{cliente_id}/polizze/{numero}` | Dettaglio della sua polizza; solo operatore |
| `GET /v1/clienti/{cliente_id}/polizze/{numero}/rate` | Rate; solo operatore |
| `GET /v1/clienti/{cliente_id}/polizze/{numero}/sinistri` | Sinistri; solo operatore |
| `POST /v1/clienti/{cliente_id}/polizze/{numero}/sinistri` | Apertura sinistro e audit; scope `sinistri:write` |

I sinistri includono anche quelli chiusi. `?solo_aperti=true` esclude liquidati, respinti e
chiusi. Le risposte contrattuali includono `meta.data_riferimento` e `meta.versione_dati`
(SHA-256 del seed). Gli importi sono stringhe decimali con due cifre: `"633.80"`.
Le risposte operatore sulle polizze includono anche `cliente_id`, per mantenere esplicito
il cliente cui si riferiscono i dati.

La ricerca clienti accetta `q` (massimo 254 caratteri), `limite` (1–100, default 20) e `offset`
(da zero). Restituisce `clienti`, `totale`, `limite`, `offset` e metadati. I risultati contengono
ID, nome, cognome, email e numero di polizze; le omonimie richiedono una selezione esplicita.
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
Verifica del **14 dicembre 2026: 84 test passati**, inclusi unicità email nel DB, ricerca
esatta, revoca, creazione/modifica, revisioni obsolete, permessi SQL, audit atomico e rollback
della migrazione in presenza di duplicati reali.
La migrazione 4 è applicata al Docker demo: sei email distinte, nove polizze, hash e data del
golden set invariati. Verificati anche riconoscimento mittenti dal back office e isolamento
dei sei clienti nel portale. I report generati rimangono in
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
`migrations/003_email_clienti.sql` rende l'email univoca e aggiunge l'evento di audit della
ricerca mittente. Il [back office](../backoffice/README.md#dati-e-approvazioni) usa questa API
per comporre il contesto delle bozze e ricontrollare l'associazione prima dell'approvazione.
`migrations/004_anagrafica.sql` aggiunge revisioni dei contatti e audit delle scritture del pannello.
`migrations/005_sinistri.sql` registra le aperture dei sinistri e il relativo numero nell'audit.

Il modulo prodotti usa già `assistente/gestionale.py`: dall'associazione persistente dell'account
il backend genera un JWT cliente di due minuti, legge `/v1/me/polizze` e i relativi dettagli.
Il browser non riceve il JWT né può scegliere il cliente. Il database `assistente_demo` mantiene
account e associazioni separati dai dati assicurativi; nessuna modifica alle API del gestionale.
Account non associato, elenco vuoto e API indisponibile sono gestiti come casi distinti.

Il collegamento al contesto dell'assistente segue questo percorso:

```mermaid
flowchart LR
    S[Cliente autenticato sul sito] --> B[Backend sito: identità dalla sessione]
    B --> A[API gestionale]
    A --> D[(PostgreSQL: gestionale_demo)]
    A --> J[Dati JSON del cliente]
    J --> C[Composizione del contesto]
    R[Retrieval: chunk e glossario] --> C
    C --> L[LLM]
```

Restano da implementare la chat dell'operatore e il login unificato degli operatori; il back
office ha già sessioni dedicate e un adattatore con campi consentiti per il modello.
La chat clienti richiede un chiarimento se la polizza è ambigua e usa prodotto/edizione
per le richieste miste. I dati personali vengono letti dal gestionale a ogni turno e non
vengono aggiunti alla knowledge base documentale.
