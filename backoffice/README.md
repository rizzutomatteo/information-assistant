# Back office: posta e calendario dell'assicuratore (prototipo)

Componente di back office: solo il ruolo **assicuratore** può usarlo.
Il worker sincronizza le conversazioni Gmail e prepara le risposte con Gemini. L'operatore
consulta lo storico, modifica la risposta e la **invia direttamente dal pannello**. Gli
appuntamenti provvisori richiedono un'approvazione esplicita nella scheda della conversazione.

## Integrazione Docker con sito e gestionale

Il codice del branch `feat/backoffice` è stato importato con un'integrazione squash, conservando
il portale e il gestionale esistenti.
Il pannello web espone il flusso **conversazione → riconoscimento cliente → risposta automatica
modificabile → invio operatore → conversazione successiva**.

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

La navigazione **Posta / Clienti / Domande** è comune all'area operatore. Il build Compose copia
dal portale il marchio, la palette e i font Jakarta, così il tema Velaria è condiviso
anche quando il back office viene eseguito da solo. L'interfaccia usa etichette
operative e messaggi di stato impersonali; conteggi e risultati sono nell'elenco, senza
riquadri introduttivi o istruzioni permanenti. Le informazioni sulle associazioni degli account
e sul funzionamento del sistema restano nella documentazione.

La scrivania presenta indicatori compatti a icona per Gestionale, Gemini e Google, con stato
testuale nel tooltip e nell'etichetta accessibile. Gestionale indica una lettura autenticata
riuscita; Gemini indica la presenza della chiave configurata; Google indica un account con
refresh token presente. Le conferme di salvataggio e gli errori rimangono nel flusso operativo.

### Domande della chat

La voce **Domande** apre <http://localhost:8005/domande>. Il registro del portale conserva
in PostgreSQL la domanda, la lingua, la data e il motivo. Il registro include le **Risposte
preimpostate** della demo, le richieste **Fuori ambito Velaria**, le domande con **Fonti
insufficienti**, gli errori del servizio e i flussi senza risposta finale. Le voci con
fonti insufficienti sono candidate da rivedere per il corpus FAQ. Le risposte generate
con fonti, le normali richieste di login e le interruzioni volontarie restano escluse.

Il dato è visibile con la sessione operatore. Il back office lo legge dal portale con un
segreto dedicato. Il registro conserva il testo originale, senza associare account,
email di profilo, storico o contenuti delle polizze. Per attivarlo in locale eseguire
`python3 assistente/scripts/collega_chat.py` prima di `python3 backoffice/avvia.py avvia`.
Le domande già trascorse non sono recuperate. La pubblicazione delle FAQ è separata.

### Posta per conversazioni e coda automatica

`GET /` serve `pagine/conversazioni.html`. A sinistra si trovano conversazioni e filtri; al
centro lo storico cronologico, la risposta modificabile e il pannello apribile con le polizze.
Le vecchie bozze non vengono rigenerate quando si apre una scheda. Le modifiche al testo
vengono salvate automaticamente; **Chiudi scheda** salva e svuota la selezione. **Da gestire
dopo** e **Concludi** aggiornano lo stato locale e passano alla successiva risposta pronta.
Concludere una conversazione non archivia né cancella i messaggi in Gmail.

| Stato | Significato |
|---|---|
| Da preparare / In preparazione | Elaborazione in background |
| Da revisionare | Risposta disponibile per modifica e invio |
| In attesa del cliente | Risposta inviata dal pannello o rilevata in Gmail |
| Rimandata | Gestione rinviata dall'operatore |
| Conclusa | Chiusura locale, riaperta se arriva una nuova risposta |
| Esclusa | Spam, pubblicità o messaggio non pertinente: nessuna risposta proposta |
| Preparazione non riuscita | Nessun retry continuo; comando Rigenera disponibile |
| Invio da verificare | Esito incerto, reinvio bloccato; verifica nella posta inviata |

Il worker gira nel container API, anche senza una pagina aperta. Per impostazione predefinita
sincronizza ogni **60 secondi**, importa fino a **250 thread in inbox negli ultimi 7 giorni**
e aggiorna anche quelli già seguiti e non conclusi. Ogni thread viene recuperato completo,
compresi i messaggi precedenti ai 7 giorni e quelli inviati dall'agenzia. Le bozze Gmail sono
escluse dallo storico passato al modello. Gli allegati sono elencati ma non vengono scaricati
o analizzati. Messaggi HTML sono convertiti in testo; il browser non esegue HTML della posta.

`BACKOFFICE_AUTOMAZIONE_POSTA=false` sospende il worker; `BACKOFFICE_INTERVALLO_POSTA` configura
l'intervallo in secondi, minimo 15. Le variabili possono essere aggiunte a `google.txt` e
applicate con il launcher. **Sincronizza** richiede un ciclo anticipato al worker attivo.
La revoca dell'operatore nel gestionale interrompe anche sincronizzazione e preparazione.

Lo stato operativo del prototipo risiede in **SQLite** (`backoffice/dati/conversazioni.sqlite3`,
permessi `0600`) nel volume persistente già montato. PostgreSQL conserva anagrafiche e dati
assicurativi. La chiave della conversazione comprende operatore, casella e thread Gmail;
gli aggiornamenti sono transazionali e versionati. Il worker è unico sul volume, con lock
di processo; le generazioni interrotte riprendono al riavvio e gli invii interrotti passano
a verifica. Non servono container, servizi di coda o dipendenze aggiuntivi.

Gemini riceve gli ultimi otto messaggi e un riepilogo progressivo dei precedenti; tutti i
blocchi precedenti vengono letti per comporlo. Le mascherature esistenti si applicano allo
storico e al riepilogo in ingresso. Anche il retrieval usa il contesto dei messaggi precedenti
per interpretare le domande di seguito. Il mittente dell'ultimo messaggio ricevuto determina
l'anagrafica consultabile; thread e cliente non vengono dedotti dal testo del modello.

**Invia e successiva** invia una risposta al mittente dell'ultimo messaggio ricevuto, mantenendo
thread, oggetto e intestazioni di risposta. Non è un «rispondi a tutti». Prima dell'invio
il backend rilegge il thread e controlla casella, revisione, associazione del cliente e dati
contrattuali. Un nuovo messaggio invalida la proposta e conserva il testo modificato nella
sezione **Bozza precedente**. Le modifiche concorrenti nella stessa versione non si sovrascrivono.
Il controllo sul thread precede immediatamente l'invio; Gmail non offre una transazione unica
che comprenda lettura del thread e spedizione.

L'intenzione di invio, il testo e un Message-ID stabile vengono persistiti prima della chiamata
Gmail, eseguita senza retry automatici. In caso di timeout, **Verifica invio** cerca quel
Message-ID nella posta inviata e riconcilia l'esito senza spedire di nuovo. Se l'invio non
è riscontrato, la conversazione resta bloccata e richiede una verifica in Gmail.
Gli invii rilevati fuori dal pannello aggiornano lo stato al ciclo di sincronizzazione.
Le bozze dell'interfaccia restano locali al pannello; bozze Gmail preesistenti restano separate.

La casella **Crea appuntamento provvisorio** abilita l'azione Calendar dopo l'invio dell'email.
Lo slot viene ricontrollato e l'evento ha ID deterministico, senza invitati o notifiche. Un
errore Calendar conserva l'esito dell'email: **Verifica appuntamento** recupera o riprova lo
stesso evento senza reinviare la risposta. Le segnalazioni pendenti sopravvivono ai messaggi
successivi nella conversazione.

Riferimenti: [thread Gmail](https://developers.google.com/workspace/gmail/api/guides/threads),
[invio Gmail](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.messages/send).

### Disponibilità per gli appuntamenti

L'analisi distingue finestre vincolanti (`disponibilita`: date iniziale/finale incluse e fascia)
dalle preferenze puntuali. **Dal 20 dicembre in poi** significa tutti i giorni dal 20 compreso,
non il solo 20. `prima_possibile` non annulla i vincoli. Gli slot vengono prima filtrati per
disponibilità, orari lun–ven dell'agenzia e calendario; eventuali preferenze ordinano soltanto
gli slot compatibili. Se non ce ne sono nei 14 giorni consultati, la risposta chiede altri
giorni/fasce e non propone date esterne alla disponibilità.

L'estrazione usa la data del messaggio e lo storico della conversazione; il testo citato delle
email precedenti viene rimosso da ciascun messaggio passato al modello, senza alterare lo storico
visibile. Un controllo indipendente riscontra i limiti numerici italiani espliciti
(`dal`, `a partire dal`, `non prima del`, `dopo il`, `entro il`, `fino al`, `prima del`, con mese
esteso e anno facoltativo). Le forme più complesse restano affidate all'estrazione strutturata;
gli intervalli contraddittori vengono rifiutati.

Date proposte e alternative sono formattate dal backend, senza una successiva riscrittura
generativa degli orari. Prima di inviare la proposta o creare un evento si ricontrollano
versione, disponibilità e scadenza degli slot. Le vecchie proposte non ancora inviate vengono
rivalutate al riavvio; le bozze modificate e i rinvii sono conservati. Messaggi inviati ed eventi
già esistenti non vengono riscritti o corretti automaticamente.

Regressione del **15 dicembre 2026**: la richiesta e il sollecito «libera dal 20 dicembre in poi»
con calendario libero producono **lunedì 21 dicembre alle 09:00**, perché il 20 è domenica.
Le proposte del 15 e 16 vengono rifiutate. Verificati anche giorni esatti senza slot, fasce,
calendario occupato, intervalli oltre l'orizzonte di ricerca e cambio d'anno.

### Conferma dell'appuntamento nella conversazione

L'analisi distingue `azione_appuntamento=proposta` da `conferma`, con un eventuale
`orario_confermato` completo di fuso. La coda conserva la proposta realmente inviata, le
alternative e la chiave dell'evento. Non basta una data dedotta dallo storico: la conferma
deve riferirsi all'ultima proposta inviata dal pannello allo stesso interlocutore, senza
altri messaggi dell'agenzia intervenuti. La prima proposta è mantenuta anche se Calendar
non aveva ricevuto un evento provvisorio.

Il backend accetta solo un orario presente nella proposta inviata e ancora futuro, riscontra
i giorni e gli orari espliciti del messaggio e rifiuta selezioni ambigue. Una semplice frase
come «Confermo, grazie» accetta la proposta principale; una data senza ora che corrisponde a
più alternative richiede un chiarimento. Non si scelgono nuovi slot per rispondere a una
conferma non univoca. L'interpretazione semantica resta affidata a Gemini e alla revisione
dell'operatore; non è un riconoscitore completo di ogni espressione temporale.

La scheda mostra **Conferma appuntamento** e il pulsante **Conferma e invia**. Questa azione
richiede il salvataggio Calendar: il controllo è selezionato e il backend impedisce di
inviare una conferma senza salvare l'appuntamento. Rilegge gli impegni nello slot escludendo
solo l'evento provvisorio della stessa proposta; altri eventi sovrapposti bloccano l'azione.
Le pagine successive della risposta Calendar vengono lette tutte.

Se esiste il provvisorio viene aggiornato lo stesso evento a `confirmed`, anche quando il
cliente sceglie un'alternativa. L'aggiornamento usa l'ETag; un evento annullato, con invitati
o ricorrenze aggiunti richiede verifica. Se non esiste, viene creato direttamente un evento
confermato con lo stesso ID deterministico della proposta. Il retry non aggiunge una seconda
prenotazione. Nessun invitato o invito Calendar viene aggiunto dal sistema.

Per la conferma l'ordine è **salvataggio Calendar → invio email**. Un errore Calendar blocca
l'email e lascia la conversazione da revisionare. Se l'email fallisce dopo il salvataggio,
l'evento resta registrato e l'esito Gmail viene verificato senza reinvii automatici.
Non esiste una transazione unica fra Gmail e Calendar: anche l'occupazione di uno slot da
parte di altri sistemi subito dopo il controllo richiederà verifica dell'operatore.
Le vecchie anteprime di appuntamento vengono rigenerate tramite la versione 2 del controllo.
Gli endpoint legacy delle bozze non applicano le conferme: occorre usare la conversazione.

Riferimenti Calendar: [elenco degli eventi](https://developers.google.com/workspace/calendar/api/v3/reference/events/list),
[aggiornamento parziale](https://developers.google.com/workspace/calendar/api/v3/reference/events/patch).

### Filtro prima della generazione

La classificazione precede recupero dei dati assicurativi, retrieval e scrittura della risposta.
Solo `appuntamento` e `richiesta_assicurativa` arrivano al generatore. `spam`, `pubblicita` e
`non_pertinente` producono una scheda **Esclusa**, senza testo proposto né appuntamento.
Il filtro si applica anche ai mittenti già presenti nell'anagrafica; una richiesta legittima
di un mittente sconosciuto resta ammessa. Il prompt distingue chi richiede assistenza o un
preventivo da chi vende prodotti all'agenzia, anche se la promozione riguarda assicurazioni.

Il filtro **Escluse** consente di consultare questi messaggi; sono nascosti dall'elenco
**Da gestire**. **Rivaluta** ripete la classificazione; **Segna come pertinente** è una scelta
esplicita dell'operatore che riabilita la preparazione per il messaggio corrente. Una nuova
email nello stesso thread torna alla classificazione automatica. La generazione non invia
mai la risposta: resta richiesto il comando di invio dell'operatore.

Il backend rifiuta l'invio delle risposte escluse anche se la richiesta viene costruita fuori
dall'interfaccia. La stessa protezione vale per le vecchie API delle anteprime e lo script CLI.
La classificazione usa comunque Gemini; viene evitata la successiva chiamata di generazione
per i messaggi esclusi. Le classificazioni possono richiedere revisione umana.

Al primo avvio della nuova versione il filtro viene applicato alla coda esistente: proposte
già classificate spam/non pertinenti vengono escluse; le altre proposte attive sono rivalutate.
Le modifiche manuali sono conservate come bozze precedenti, le conversazioni rimandate restano
rimandate e vengono rivalutate alla riapertura. Invii completati o dall'esito incerto restano
intatti. Questa operazione aggiorna soltanto lo stato locale, senza archiviare, cancellare o
spostare email in Gmail.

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

### Sinistri nella scheda cliente

Sotto ogni polizza, **Sinistri →** apre l'elenco completo, inclusi liquidati, respinti e
chiusi. La scheda mostra date, garanzia, descrizione, referente, eventuale motivo e importo
liquidato. **Apri sinistro** registra una nuova segnalazione su quella polizza, con stato
iniziale `aperto`. La creazione delle polizze e la modifica dello stato dei sinistri restano
fuori da questo blocco.

Le API del pannello sono `GET` e `POST` sul percorso
`/api/gestionale/clienti/{cliente}/polizze/{polizza}/sinistri`: richiedono la sessione operatore
e il controllo dell'abilitazione a ogni chiamata. Solo il POST riceve il JWT con scope
`sinistri:write`; i token di consultazione, anagrafica e contesto LLM non lo includono.
Il browser non riceve JWT o credenziali SQL. Il gestionale verifica l'appartenenza della
polizza e salva sinistro e audit nella stessa transazione. Un identificativo UUID impedisce
duplicati se il salvataggio viene ripetuto dopo un timeout.

Contratto, body di prova e aggiornamento dei permessi:
[consultazione e apertura dei sinistri](../gestionale/README.md#consultazione-e-apertura-dei-sinistri).

Il prossimo blocco è la creazione delle polizze e il collegamento ai documenti per prodotto
ed edizione. La gestione degli account di accesso resta distinta dall'anagrafica.

### Configurazione e collegamento Google

Il launcher legge `assistente/.env.gestionale.local` per il collegamento al gestionale e
`segreti_velaria/google.txt` per gli override. La cartella dei segreti è ignorata da Git e Docker;
viene montata a runtime, con scrittura consentita per il rinnovo atomico del token OAuth.
UID e GID dell'host vengono passati al container per rispettare i permessi `0600`/`0700`.
Storico, coda e anteprime persistono in `backoffice/dati/`, ignorata da Git e dalle build.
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
Il cliente associato alla conversazione è di sola lettura. Il backend ripete il controllo
prima della generazione e dell'invio: il browser non può scegliere un destinatario o cliente
arbitrario per la conversazione. Un errore del gestionale interrompe la procedura.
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

Sincronizzazione e preparazione automatica eseguono soltanto letture su Google; gli stati e
i testi proposti sono salvati localmente. Per gli appuntamenti si legge soltanto free/busy.
Invio e creazione evento partono dai comandi espliciti dell'operatore; gli orari usano `Europe/Rome`.

Per compatibilità restano le API precedenti `/api/anteprime` e `/{id}/applica`: generano una
bozza Gmail e un eventuale evento, senza invio. La loro scadenza resta di 30 minuti e non sono
usate dalla nuova pagina. Le conversazioni usano invece versione del thread e controllo dei
dati correnti prima di ogni invio.

La mascheratura del testo resta quella a espressioni regolari del prototipo originale:
non è un riconoscimento completo dei dati personali. Le bozze richiedono la revisione umana.

### Verifiche e comandi

Per il collaudo manuale e la presentazione: [cinque scenari completi con email, passaggi,
esiti attesi e verbale](../docs/demo_prototipo.md).

Aggiornamento del **15 dicembre 2026**: **110 test back office e 93 test gestionale passati**.
Le nuove verifiche coprono conferma dello slot principale e di un'alternativa, ambiguità,
conflitti con altri eventi, riuso del provvisorio, creazione diretta del confermato, errore
Calendar prima dell'email, idempotenza delle aperture sinistri, audit atomico, scope distinti
e isolamento fra clienti. Google e Gemini sono simulati nei test; nessuna email viene inviata.
Verificate anche sintassi JavaScript e corrispondenza degli ID delle due pagine. La verifica
visiva interattiva resta da eseguire nel browser.
Applicata la migrazione 5 sul database locale e riavviate le due API: entrambe risultano
healthy. La prova HTTP legge **6 clienti, 9 polizze e 3 sinistri** dalla nuova API del pannello;
verificati anche isolamento e logout dei sei account sul portale. Non sono stati aggiunti
sinistri di prova permanenti né inviati messaggi o creati eventi Google durante le verifiche.

```bash
python3 backoffice/avvia.py test       # test in Docker, Google e LLM simulati
python3 backoffice/prova_api.py        # HTTP reale: accesso, clienti, mittenti, polizze, logout
python3 backoffice/prova_api.py --scrittura  # crea/modifica e poi rimuove un cliente temporaneo locale
python3 backoffice/avvia.py stato
python3 backoffice/avvia.py ferma      # ferma soltanto il back office
```

Lo script HTTP non richiede chiamate a Gemini, Gmail o Calendar e non invia email. Inoltra
esplicitamente il cookie `Secure` per la prova locale; il browser va aperto su `localhost` o in
HTTPS. Nel container avviato, il worker automatico continua indipendentemente dallo script.
La modalità `--scrittura` verifica anche email duplicata, revisione obsoleta e riconoscimento
del mittente dopo la modifica. La pulizia usa il ruolo owner dal container tools e riguarda
solo gli indirizzi univoci generati dalla prova, senza identità né polizze. Le voci audit restano.

La precedente verifica del **14 dicembre 2026** aveva superato **29 test del back office e 84
del gestionale**,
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

Per il nuovo flusso la suite verifica anche storico ricevuto/inviato, mascheratura e riepilogo,
persistenza dopo riavvio, preparazione automatica senza invii, email sopraggiunte, bozze
concorrenti, doppio clic, account cambiato, revoca, esiti incerti e recupero Calendar separato
dall'invio. Google e Gemini sono simulati in tutte le prove di spedizione.

Verifica del nuovo flusso, **14 dicembre 2026: 59 test del back office passati**, Ruff e
sintassi JavaScript/riferimenti HTML verificati. Sul Docker aggiornato sono passati i controlli
HTTP su accesso, anagrafiche, polizze, mittenti, logout e coda riservata. La sincronizzazione
reale ha importato **8 conversazioni con 8 risposte preparate**, senza errori rilevati;
nessuna email o evento sono stati inviati/creati durante la verifica. Il browser integrato
non è disponibile per il controllo grafico interattivo. Gli allegati restano solo elencati.

Correzione del filtro, **15 dicembre 2026: 75 test del back office passati**, inclusi spam,
pubblicità e non pertinenza per clienti noti e sconosciuti, assenza di chiamate a generatore,
polizze e retrieval, blocco delle API di invio, migrazione delle proposte e recupero dei falsi
positivi. Google e Gemini simulati nei test; controllati Ruff e sintassi/riferimenti HTML.
Sul Docker aggiornato: **4 conversazioni da revisionare, 2 escluse e 2 rimandate**;
nessuna proposta di risposta presente per le conversazioni escluse. Verifiche HTTP di
accesso, clienti, polizze, mittenti, coda e logout superate. Nessun invio o spostamento Gmail.

Correzione appuntamenti, **15 dicembre 2026: 95 test del back office passati**. Calendario,
Gemini e spedizioni simulati nei test; Ruff superato. Nessuna risposta reale inviata durante
la verifica del problema delle disponibilità.
Sul Docker aggiornato è stata rigenerata anche la conversazione reale: disponibilità dal
20 dicembre 2026 senza data finale, proposta **21 dicembre alle 09:00**, alternative
**22 dicembre alle 09:00 e 10:00**. Superati i controlli HTTP; nessuna correzione inviata
automaticamente e nessuna modifica a eventi già esistenti.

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
| non pertinente | nessuna risposta | nessuna risposta |
| pubblicità | nessuna risposta | nessuna risposta |
| spam | nessuna risposta | nessuna risposta |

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
