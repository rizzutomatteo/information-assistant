# Cinque scenari per la dimostrazione del prototipo

Scaletta di collaudo manuale e presentazione, preparata il 15 dicembre 2026.
Per ogni scenario mostrare un'azione, l'esito nell'interfaccia e il dato che lo conferma.
Fare prima un giro completo di prova; durante la presentazione usare oggetti email con
un nuovo identificativo, per esempio `DEMO-B-03`, senza riutilizzare i vecchi thread.

## Preparazione

- Portale clienti: <http://localhost:8002>.
- Posta operatore: <http://localhost:8005>.
- Gestionale: <http://localhost:8005/gestionale>.
- Aprire anche Gmail dell'agenzia e il suo Google Calendar per mostrare gli effetti degli invii.
- Usare due indirizzi mittenti di prova: **A**, associato a `cli-01`, e **B**, assente
  dall'anagrafica. Conta l'indirizzo effettivo nel campo From. Usare caselle controllate dai
  partecipanti alla prova.
- Nel gestionale associare A a `cli-01`, annotando privatamente l'email precedente se deve
  essere ripristinata. Verificare che B non sia presente fra i clienti.
- Preparare gli accessi demo `MarioRossi`, `cliente02` e quello operatore. Il portale e il
  back office usano sessioni distinte: aprirli in profili browser diversi semplifica la demo.
- I dati assicurativi iniziali hanno data di riferimento **24 novembre 2026**. Stati e scadenze
  restano quelli della fotografia demo; le nuove aperture e gli appuntamenti hanno le proprie date.
- Le email devono arrivare nella **Posta in arrivo**. Il worker sincronizza ogni 60 secondi;
  attenderne poi la preparazione, oppure usare **Sincronizza**. L'ordine di arrivo delle bozze
  non è garantito. Cercare i casi tramite il prefisso `DEMO`.

Aggiornamento del 16 dicembre 2026: il portale dispone anche della chat collegata al gestionale
e al RAG, con Gemini per le risposte. Sono avviati anche API RAG e servizio degli embedding.
La chat operatore resta un passaggio successivo. Prima della presentazione eseguire il
[collaudo della chat](../assistente/README.md#chat-front-office-collegata-al-gestionale-e-al-rag).

## 1. Accesso cliente e separazione dei dati

Per la presentazione in inglese, selezionare **English** nel portale e usare questa sequenza:

1. **Who is the Italian Prime minister?** La chat rimanda al perimetro assicurativo.
2. **Compare your policies with those from other insurance companies.** Spiega quali
   aspetti delle polizze Velaria può descrivere e quali dati servirebbero per un confronto.
3. **What kind of insurance policies do you offer for vehicles?** Elenca auto, moto,
   furgoni e altre categorie e apre come fonte i documenti sulle polizze veicoli.
4. **Is a tow truck included in my policy?** Da ospite chiede l'accesso.
5. Accedere come **`MarioRossi`** e ripetere **Is a tow truck included in my policy?**.
   La polizza `VA-2025-001101` non elenca l'Assistenza Stradale. La risposta cita
   la polizza letta dal gestionale e la FAQ pubblica.

Queste frasi hanno regole dedicate nel backend del front office. Il caso del carro attrezzi
legge le garanzie della sessione corrente. Per mostrare il percorso Gemini, aggiungere una
domanda diversa, per esempio **What is my annual premium?**.

**Obiettivo:** dimostrare il collegamento tra account del sito e polizze del gestionale.

1. Entrare nel portale come `MarioRossi` e aprire **I miei prodotti**.
2. Mostrare la polizza `VA-2025-001101`, Velaria Auto, e i relativi dettagli.
3. Uscire e accedere come `cliente02`.
4. Mostrare le tre polizze: Auto `VA-2026-002201`, Moto `VM-2026-002202`,
   Casa `VC-2026-002203`.
5. Aprire il gestionale con l'accesso operatore e cercare entrambi i clienti.

Per mostrare anche la chat, da ospite chiedere «Mostra le mie polizze»: deve richiedere
l'accesso. Come `MarioRossi`, chiedere «Qual è il premio annuo della mia polizza?» e poi
«E quando scade?»: deve usare il gestionale e mantenere il riferimento. Chiedere quindi
la polizza `VA-2026-002201` del cliente `cli-02`: l'accesso deve essere rifiutato.
Da ospite, una domanda come «Che cos'è la franchigia?» deve consultare le fonti pubbliche.
Per mostrare una domanda mista, come `MarioRossi` chiedere «Secondo i documenti della mia
polizza Auto, quali condizioni si applicano ai cristalli?»: controllare che le citazioni
comprendano sia il gestionale sia un documento dell'edizione **07/2025**.

**Esito atteso:** il primo cliente vede una polizza, il secondo tre; la polizza del primo
non compare fra quelle del secondo. L'operatore può consultare entrambi. Al logout l'area
personale richiede nuovamente l'accesso.

**Da mostrare al professore:** le due schermate prodotti e la vista operatore.
La verifica tecnica dell'isolamento è ripetibile con
`python3 assistente/scripts/prova_gestionale.py`; la sola differenza fra gli elenchi non
dimostra tutti i controlli di autorizzazione delle API.

## 2. Anagrafica, apertura e persistenza di un sinistro

**Obiettivo:** mostrare scritture reali sul gestionale e controlli sui dati.

1. Usare **Nuovo cliente** per creare una scheda dimostrativa, con un'email univoca come
   `demo-prof-1512-a@example.test`. Per una nuova esecuzione cambiare il suffisso.
2. Modificarne il telefono, salvare e ricaricare la pagina: il valore deve restare.
3. Provare a creare un'altra scheda con la stessa email: il salvataggio deve essere rifiutato.
4. Cercare `cli-01`, aprire la polizza `VA-2025-001101` e premere **Sinistri →**.
5. Mostrare il sinistro esistente `SIN-2026-004512`, in perizia.
6. Premere **Apri sinistro** e inserire:

   | Campo | Valore dimostrativo |
   | --- | --- |
   | Data evento | 20 novembre 2026 |
   | Garanzia interessata | RC auto |
   | Descrizione | DEMO-B-02 — Tamponamento denunciato dal cliente |
   | Referente | Operatore demo |
   | Telefono referente | 0000000000 |

7. Salvare, annotare il numero assegnato e ricaricare la scheda.

**Esito atteso:** il nuovo sinistro compare con stato **aperto**, numero assegnato dal backend
e data di apertura odierna. Il sinistro preesistente mantiene il proprio stato. L'email
duplicata non produce una seconda anagrafica.

**Da mostrare al professore:** elenco prima e dopo l'apertura, persistenza dopo il refresh,
errore sull'email duplicata. Il nuovo cliente creato al punto 1 non ha polizze: l'apertura
del sinistro va quindi effettuata sulla polizza esistente di `cli-01`.

L'apertura registra una segnalazione; la valutazione della copertura e la liquidazione
restano attività distinte. La creazione delle polizze e l'aggiornamento dello stato dei
sinistri non sono ancora presenti nell'interfaccia.

## 3. Email del cliente riconosciuto e conversazione su più messaggi

**Obiettivo:** dimostrare associazione del mittente, lettura dal gestionale, revisione e invio.

Da **A**, inviare all'agenzia una nuova email:

```text
Oggetto: DEMO-B-03 — Stato pratica

Buongiorno,
vorrei conoscere lo stato del sinistro SIN-2026-004512
collegato alla mia polizza VA-2025-001101.
Grazie.
```

1. Attendere la scheda in Posta e mostrare l'associazione automatica a `cli-01`.
2. Confrontare la bozza con il sinistro nel gestionale: lo stato atteso è **in perizia**.
3. Modificare una frase della bozza, cambiare scheda e riaprirla per mostrare il salvataggio.
4. Facoltativamente premere **Da gestire dopo**, aprire il filtro **Rimandate** e poi **Riapri**.
5. Revisionare il contenuto e premere **Invia e successiva**.
6. Dalla casella A rispondere **nello stesso thread**:

```text
Grazie. Qual è il premio annuo della stessa polizza?
```

7. Attendere la nuova bozza e mostrare lo storico con messaggi ricevuti e inviati.
8. Verificare l'importo sul gestionale prima dell'eventuale secondo invio. Nel dataset
   iniziale il premio annuo di questa polizza è **633,80 euro**.
9. A lavorazione terminata premere **Concludi** e mostrare la conversazione nel filtro **Concluse**.

**Esito atteso:** una sola conversazione contiene la domanda, la risposta e il seguito;
il seguito usa il riferimento precedente. La nuova email riattiva la lavorazione senza
mescolare altri clienti. La preparazione automatica non invia email: l'invio parte dal comando
dell'operatore e la risposta è visibile anche in Gmail.

**Da mostrare al professore:** dato sorgente, bozza modificabile, messaggio effettivamente
ricevuto da A e storico del thread. Questa risposta usa il gestionale; l'eventuale avviso
di fonti documentali assenti riflette il RAG non avviato.

## 4. Nuovo contatto, vincoli di disponibilità e conferma appuntamento

**Obiettivo:** mostrare una conversazione completa fino alla prenotazione confermata.

Da **B**, inviare all'agenzia:

```text
Oggetto: DEMO-B-04 — Appuntamento nuova polizza

Buongiorno,
vorrei un appuntamento per valutare una nuova polizza.
Sono disponibile dal 21 dicembre 2026 in poi, soltanto al mattino.
Grazie.
```

Se la prova si svolge in un'altra data, sostituire il 21 dicembre con una data futura
entro circa una settimana: la ricerca attuale consulta i successivi 14 giorni.

1. Mostrare che B è trattato come **nuovo contatto**, senza polizze personali associate.
2. Verificare che proposta e alternative rispettino data minima e fascia mattutina.
   Gli orari concreti dipendono dagli impegni presenti: non fissare in anticipo l'esito atteso.
3. Selezionare **Crea appuntamento provvisorio** e inviare la proposta dopo la revisione.
4. Aprire Calendar e mostrare l'evento provvisorio.
5. Dalla casella B rispondere nello stesso thread, copiando data e ora realmente proposte:

```text
Confermo il 21 dicembre 2026 alle 09:00.
```

6. Attendere la nuova bozza: deve mantenere esattamente lo slot accettato.
7. Premere **Conferma e invia** e mostrare lo stesso evento ora confermato.

**Esito atteso:** nessuno slot precedente al limite o esterno alla mattina; la conferma usa
uno degli orari realmente inviati. Calendar contiene **un solo appuntamento** per questa
prenotazione, con lo stesso ID dell'evento provvisorio. La conferma è salvata prima di
spedire l'email. L'operatore approva entrambi gli invii.

**Da mostrare al professore:** richiesta con vincolo, proposta, accettazione nello stesso
thread, evento prima e dopo. Da Calendar confrontare il collegamento all'evento prima e dopo,
oppure il suo ID tramite API: vedere una sola riga è una verifica visiva aggiuntiva.

**Variante da provare prima della presentazione:** dopo la proposta inserire manualmente
un altro evento occupato sullo stesso slot. La conferma deve essere bloccata senza inviare
l'email di conferma. Rimuovere poi soltanto l'impegno creato per questa prova e riprendere.

## 5. Pubblicità esclusa anche se proviene da un cliente

**Obiettivo:** mostrare che il riconoscimento del cliente non rende pertinente qualsiasi email.

Da **A**, con una nuova conversazione separata dal caso 3:

```text
Oggetto: DEMO-B-05 — Newsletter promozionale

Newsletter commerciale di prova.
Solo per oggi: sconto del 50% sui nostri accessori per ufficio.
Visiti il nostro negozio e approfitti delle offerte della settimana.
Questa comunicazione promuove i nostri prodotti; non richiede assistenza assicurativa.
```

1. Verificare che il messaggio sia arrivato nella Posta in arrivo dell'agenzia.
2. Attendere la classificazione e aprire il filtro **Escluse**.
3. Aprire la scheda: deve mancare una bozza di risposta e non deve essere disponibile l'invio.
4. Controllare che non siano comparsi messaggi in uscita o eventi Calendar relativi al caso.

**Esito atteso:** classificazione pubblicità ed esclusione dalla preparazione della risposta,
anche se A è un cliente noto. L'esclusione riguarda la coda del pannello e non sposta
automaticamente l'email nella cartella Spam di Gmail.

**Da mostrare al professore:** il testo promozionale, il filtro **Escluse** e l'assenza del
testo proposto. La classificazione usa un LLM: una classificazione errata è un difetto da
registrare, non va corretta di nascosto per presentare la prova come riuscita.

## Verbale della prova

| Caso | Esito da verificare | Risultato | Evidenza |
| --- | --- | --- | --- |
| 1 | Account diversi, polizze corrette, operatore con consultazione completa | Da eseguire | Schermate prodotti |
| 2 | Contatti persistenti, email univoca, nuovo sinistro aperto e persistente | Da eseguire | Scheda e numero sinistro |
| 3 | Mittente riconosciuto, dato corretto, invio supervisionato, seguito nello stesso thread | Da eseguire | Thread Gmail e scheda Posta |
| 4 | Vincoli rispettati, slot confermato, un solo evento Calendar | Da eseguire | Thread ed evento prima/dopo |
| 5 | Pubblicità esclusa, assenza di bozza e azioni esterne | Da eseguire | Scheda Escluse |

Segnare **PASS** soltanto dopo aver controllato l'esito; altrimenti annotare errore,
oggetto email, data e schermata. Non salvare token, password o dati personali nel verbale.

Per ripetere la demo usare nuovi oggetti email e un nuovo identificativo per i dati creati.
Le conversazioni completate si possono concludere e filtrare. Non svuotare il database o
cancellare i volumi Docker per ripulire lo schermo. Gli appuntamenti dimostrativi e le
eventuali modifiche ai contatti vanno rimossi o ripristinati puntualmente dopo la prova;
il gestionale non espone ancora la cancellazione dei sinistri dalla pagina.
