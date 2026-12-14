# Back office: posta e calendario dell'assicuratore (prototipo)

Componente di back office: solo il ruolo **assicuratore** può usarlo.
L'assistente legge la posta dell'agenzia su Gmail, la smista con Gemini e prepara
**bozze** di risposta e appuntamenti **provvisori** su Google Calendar.
Niente viene inviato da solo: l'assicuratore controlla e approva.

## Integrazione Docker con sito e gestionale

Il codice del branch `feat/backoffice` è stato importato con un'integrazione squash, conservando
il portale e il gestionale esistenti. Il commit finale dell'integrazione resta da creare.
Il nuovo pannello web espone un flusso supervisionato: **mail → cliente associato dal gestionale → anteprima
modificabile → approvazione → bozza Gmail e appuntamento provvisorio**.

Avvio dalla radice, con PostgreSQL e gestionale già disponibili:

```bash
python3 backoffice/avvia.py avvia
```

Il launcher usa soltanto Python standard per eseguire Docker Compose. Il codice applicativo,
gli SDK Google, la preparazione del contesto, le chiamate LLM e il callback OAuth girano nei
container. Solo i servizi remoti LLM, Gmail e Calendar restano esterni.
Il comando costruisce e avvia il back office e aggiorna il sito leggero con il collegamento
**Area operatore**. Non avvia indicizzazioni, valutazioni o modelli vocali.

- Sito: <http://localhost:8002>, collegamento **Area operatore**.
- Back office: <http://localhost:8005>, oppure `/operatore` dal sito.
- Gestionale clienti: <http://localhost:8005/gestionale>, voce **Clienti** nella navigazione.
- Accesso demo: **`operatore` / `VelariaOperatore2026!`**.
- Le API sono su <http://localhost:8005/docs>; i dati richiedono la sessione operatore.

L'accesso è dedicato al back office e distinto dal login clienti; l'unificazione SSO è una
fase successiva. `BACKOFFICE_USER`, `BACKOFFICE_PASSWORD` e `BACKOFFICE_OPERATOR` si possono
impostare in `segreti_velaria/google.txt` e applicare riavviando con il launcher.
Per la demo l'identità associata è `op-01`, già abilitata nel gestionale.

Il server firma JWT di due minuti con ruolo `operatore` e scope `polizze:read:any`.
Il gestionale verifica l'abilitazione sul database a ogni richiesta e registra gli accessi.
Un cookie del portale clienti, un ruolo nel corpo della richiesta o il mittente di una mail
non concedono accesso. I JWT restano fra i backend e non vengono consegnati al browser.
Il login ha un limite ai tentativi; la sessione dura otto ore e si perde al riavvio del processo.

La navigazione **Posta / Clienti** è comune alle due schermate. L'interfaccia usa etichette
operative e messaggi di stato impersonali; conteggi e risultati sono nell'elenco, senza
riquadri introduttivi o istruzioni permanenti. Le informazioni sulle associazioni degli account
e sul funzionamento del sistema restano nella documentazione.

La scrivania presenta indicatori compatti a icona per Gestionale, Gemini e Google, con stato
testuale nel tooltip e nell'etichetta accessibile. Gestionale indica una lettura autenticata
riuscita; Gemini indica la presenza della chiave configurata; Google indica un account con
refresh token presente. Le conferme di salvataggio e gli errori rimangono nel flusso operativo.

### Schermata gestionale: anagrafica clienti

La pagina `/gestionale` usa la stessa sessione operatore della scrivania email. Permette di:

- cercare per nome, email, codice cliente o polizza, con elenco paginato;
- creare un cliente con nome, cognome, email univoca e telefono facoltativo;
- aprire e modificare una scheda, conservando codice cliente, account e polizze;
- consultare le polizze già collegate al cliente.

I dati vengono salvati in PostgreSQL attraverso le API del gestionale, non in file o nel browser.
Una nuova anagrafica riceve un codice generato dal server; non crea automaticamente un account
per il sito. Il riconoscimento del mittente usa subito la nuova email. Se l'indirizzo cambia,
quello precedente non identifica più il cliente; le vecchie anteprime vengono ricontrollate
all'approvazione. Le email duplicate restituiscono un errore senza perdere il form compilato.

Ogni modifica porta la revisione letta dalla scheda: se un altro operatore l'ha aggiornata,
il salvataggio viene rifiutato con `409` e il pannello propone di ricaricare la scheda.
Il salvataggio e l'evento audit sono nella stessa transazione PostgreSQL.
Solo le richieste esplicite del gestionale ottengono lo scope `clienti:write`; i percorsi LLM
continuano a usare token di lettura. Il ruolo SQL dedicato può creare e aggiornare contatti,
senza modificare identità, operatori o polizze. Configurazione e aggiornamento delle installazioni
esistenti sono nel [README del gestionale](../gestionale/README.md#schermata-di-gestione-e-permessi).

Il prossimo blocco è la creazione delle polizze e il collegamento ai documenti per prodotto
ed edizione. La gestione degli account di accesso resta distinta dall'anagrafica.

### Configurazione e collegamento Google

Il launcher legge `assistente/.env.gestionale.local` per il collegamento al gestionale e
`segreti_velaria/google.txt` per gli override. La cartella dei segreti è ignorata da Git e Docker;
viene montata a runtime, con scrittura consentita per il rinnovo atomico del token OAuth.
UID e GID dell'host vengono passati al container per rispettare i permessi `0600`/`0700`.
Le anteprime persistono in `backoffice/dati/`, ignorata da Git e dalle build.
Le dipendenze runtime sono fissate in `requirements.lock`.

Con i segnaposto fittizi sono disponibili login e consultazione dei sei clienti e delle nove
polizze del gestionale. Le funzionalità esterne restituiscono un messaggio di configurazione;
non vengono simulate risposte LLM o connessioni Google riuscite.

1. Sostituire `GEMINI_API_KEY`, `GOOGLE_CLIENT_ID` e `GOOGLE_CLIENT_SECRET` in
   `segreti_velaria/google.txt`. `GEMINI_MODELLO` permette di scegliere il modello.
2. Nel client OAuth Google di tipo applicazione web autorizzare il redirect
   **`http://localhost:8080/`** e aggiungere l'account dell'agenzia fra gli utenti di test.
3. Eseguire il login dal container:

   ```bash
   python3 backoffice/avvia.py login
   ```

4. Aprire nel proprio browser l'URL mostrato nel terminale e completare il consenso.
   Il callback torna al container; `token_google.json` viene sostituito con il token reale,
   con permessi `0600`. Nessuna mail o evento vengono modificati dal comando di login.

Il token fittizio non va completato inventando stringhe: OAuth produce access e refresh token.
`prova_google.py --solo-login --no-browser` usa `host=localhost` e `bind_addr=0.0.0.0`
per consentire il callback nel container ([riferimento SDK](https://googleapis.dev/python/google-auth-oauthlib/latest/reference/google_auth_oauthlib.flow.html#google_auth_oauthlib.flow.InstalledAppFlow.run_local_server)).

### Dati e approvazioni

Il mittente viene cercato nel gestionale con `POST /v1/clienti/ricerca-email`, usando un confronto
esatto dopo rimozione degli spazi esterni e conversione in minuscolo. L'email è univoca nel DB.
Se esiste una corrispondenza, il pannello mostra automaticamente il cliente; altrimenti tratta
la mail come nuovo contatto e la bozza non riceve polizze o sinistri di altri clienti.
Il menu cliente è di sola lettura. Il backend ripete il controllo prima della generazione e
dell'approvazione: un parametro `cliente` arbitrario o una vecchia anteprima non possono
aggirare il collegamento al mittente. Un errore del gestionale interrompe la procedura.
Il match anagrafico non è una prova dell'identità del mittente: resta la revisione dell'operatore.

La migrazione 3 e l'importazione sostituiscono i vecchi `[EMAIL]` con indirizzi demo distinti
(`cli-01@clienti.velaria.example` … `cli-06@clienti.velaria.example`). Il golden set originale
rimane invariato. Per provare un mittente Gmail reale, associarlo tramite il comando owner
documentato nel [gestionale](../gestionale/README.md#email-clienti-e-riconoscimento-del-mittente).
Il contesto usa le API `/v1/clienti`: polizze, garanzie, rate e stati dei sinistri, mantenendo
la fotografia al **24 novembre 2026**. Cliente, numero polizza e versione dei dati sono
controllati prima della generazione. Dati di pagamento, contatti e note interne sono esclusi.

Quando il cliente ha una sola polizza con edizione nota, il back office può leggere anche
`/retrieval`, filtrando prodotto ed edizione (`BACKOFFICE_RAG_URL`). Se l'API RAG è spenta,
l'edizione è sconosciuta o le polizze sono più di una, l'anteprima segnala l'assenza di fonti
documentali: il prompt consente i soli fatti disponibili e richiede di verificare le coperture.
I dati personali del gestionale non vengono indicizzati nella knowledge base.

Caricare Gmail è una lettura. Preparare l'anteprima non crea bozze o eventi; per gli appuntamenti
consulta soltanto gli orari occupati. L'operatore può correggere il testo prima di approvarlo.
L'approvazione salva una **bozza**, senza inviare email, e l'eventuale evento **provvisorio**.
Lo slot viene ricontrollato subito prima della scrittura; gli orari usano `Europe/Rome`.

Le anteprime scadono dopo 30 minuti. Il loro stato persiste: un'approvazione già completata non
crea duplicati dopo un retry o un riavvio. Se una scrittura fallisce o ha esito incerto, lo stato
impedisce il retry automatico e richiede il controllo di Bozze e Calendar. L'eventuale creazione
dell'evento è registrata prima di tentare il salvataggio della bozza.

La mascheratura del testo resta quella a espressioni regolari del prototipo originale:
non è un riconoscimento completo dei dati personali. Le bozze richiedono la revisione umana.

### Verifiche e comandi

```bash
python3 backoffice/avvia.py test       # test in Docker, Google e LLM simulati
python3 backoffice/prova_api.py        # HTTP reale: accesso, clienti, mittenti, polizze, logout
python3 backoffice/prova_api.py --scrittura  # crea/modifica e poi rimuove un cliente temporaneo locale
python3 backoffice/avvia.py stato
python3 backoffice/avvia.py ferma      # ferma soltanto il back office
```

Lo script HTTP non chiama Gemini, Gmail o Calendar. Inoltra esplicitamente il cookie `Secure`
per la prova locale; il browser va aperto su `localhost` o in HTTPS.
La modalità `--scrittura` verifica anche email duplicata, revisione obsoleta e riconoscimento
del mittente dopo la modifica. La pulizia usa il ruolo owner dal container tools e riguarda
solo gli indirizzi univoci generati dalla prova, senza identità né polizze. Le voci audit restano.

Verifica del **14 dicembre 2026**: **29 test del back office e 84 del gestionale passati**,
controlli Ruff e sintassi JavaScript superati. La precedente integrazione aveva superato anche
136 test del portale. Sui Docker aggiornati sono stati verificati accesso operatore, sei clienti
e nove polizze, riconoscimento delle sei email, contatto sconosciuto, isolamento dei clienti
nel portale e logout. I test coprono anche la forzatura di un altro cliente e la modifica
dell'associazione dopo la creazione dell'anteprima. Bozze, eventi e LLM sono simulati nei test;
il test HTTP non chiama Gemini o Google, anche se sono configurate credenziali reali.
Sul Docker aggiornato è passata anche la prova HTTP `--scrittura`: creazione, lettura,
modifica, email duplicata, revisione obsoleta e riconoscimento del nuovo indirizzo. Il cliente
temporaneo è stato rimosso; rimangono i sei clienti e le nove polizze originali.
Il browser integrato non era disponibile per la verifica grafica interattiva.

## Script CLI originale

Le sezioni seguenti documentano il flusso batch importato dal branch. Anche questo script usa
ora il gestionale per riconoscere il mittente; `clienti_demo.json` non viene più utilizzato.
Il pannello web richiede approvazione prima delle scritture, mentre lo script batch conserva
le azioni indicate nella tabella seguente.

### Cosa fa lo script batch

| Categoria (decisa da Gemini) | Mittente cliente | Mittente non cliente |
|---|---|---|
| appuntamento | evento provvisorio + bozza, etichetta *Appuntamenti* | evento provvisorio + bozza, etichetta *Appuntamenti* |
| richiesta assicurativa | bozza di cortesia, etichetta *Da rispondere* | bozza di cortesia, etichetta *Da rispondere* |
| non pertinente | bozza di cortesia, etichetta *Non pertinente* | archiviata, etichetta *Non pertinente*, nessuna risposta |
| spam | bozza di cortesia, etichetta *Non pertinente* | spostata in Spam, nessuna risposta |

Ogni mail elaborata riceve anche l'etichetta **Velaria/Elaborata**, così lo script non la
elabora due volte.

**Chi fa cosa**
- Gemini capisce la mail (dati strutturati) e scrive solo il corpo della risposta.
- Il programma cerca gli orari liberi, crea eventi e bozze e aggiunge saluto e firma con il
  nome vero.

**Privacy**
- Prima di andare a Gemini, `copri_dati` sostituisce mail, IBAN, codici fiscali, telefoni e
  nome del cliente con segnaposto.
- In futuro questo lavoro lo farà Presidio.

## File

| File | Scopo |
|---|---|
| `prova_google.py` | login Google e prova di lettura di Gmail e Calendar |
| `prova_scrittura.py` | prova di scrittura: crea una bozza e un evento di test, poi chiede se cancellarli |
| `demo_appuntamenti.py` | il prototipo |
| `esempi/` | modelli dei file di configurazione, senza dati veri |

## Configurazione dello script batch

1. Crea fuori dal repository la cartella `Desktop\segreti_velaria`. In alternativa usa la
   variabile d'ambiente `VELARIA_SEGRETI` con un altro percorso.
2. Copia lì i file da `esempi/`:
   - `google.txt.esempio` → `google.txt`, con le chiavi vere;
   Per riconoscere i clienti configurare anche il collegamento al gestionale e l'operatore,
   come nella versione Docker; non è necessario un JSON locale dei clienti.
3. Lato Google Cloud servono:
   - un client OAuth di tipo "Applicazione web" con redirect `http://localhost:8080/`;
   - l'account dell'agenzia aggiunto come utente di prova.
4. Ambiti richiesti: `gmail.readonly`, `gmail.compose`, `gmail.modify`,
   `calendar.events.owned`, `calendar.events.freebusy`. Lo script non invia mai mail (crea solo
   bozze), anche se il permesso `gmail.compose` lo consentirebbe.

## Uso

```bat
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python prova_google.py
python demo_appuntamenti.py --prova
python demo_appuntamenti.py
```

Con `--prova` lo script mostra cosa farebbe, ma non scrive nulla.
Con `--modello` puoi scegliere il modello Gemini.

## Mai su GitHub

Questi file restano nella cartella dei segreti e non vanno mai nel repository:
- `google.txt`
- `token_google.json`
- `clienti_demo.json`
- `gestite.json`
- qualsiasi `client_secret*.json`

## Raffinamenti successivi

- Presidio al posto delle espressioni regolari.
- Orari configurabili.
- Versione ad agenti, con le funzioni come strumenti di Gemini.
- Login unificato con il portale clienti e account operatore persistenti.
- Selezione della singola polizza per il retrieval in presenza di più prodotti.
- Creazione delle polizze e collegamento ai documenti; anagrafica clienti già disponibile.
