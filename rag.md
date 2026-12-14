# RAG: implementazione attuale e riferimento per la relazione

Documentazione aggiornata il **12 dicembre 2026**. Il corpus ripulito è stato reindicizzato;
il recupero separato del glossario resta da integrare. La campagna di valutazione del retrieval
è descritta in [`evaluation/retrieval/`](evaluation/retrieval/README.md).

Questo documento spiega il lavoro svolto nella cartella [`rag/`](rag/README.md), le scelte
adottate e i punti ancora da completare. La relazione LaTeX contiene l'aggiornamento architetturale
del 27 novembre; le misure preliminari del 7 dicembre sono documentate qui e nei report della
campagna, senza trasferirle automaticamente nella relazione come risultati definitivi.

## 1. Che cosa è stato realizzato

È stato creato un backend locale che prepara la knowledge base, indicizza i contenuti e cerca
i passaggi pertinenti a una domanda. Espone anche un endpoint compatibile con il contratto
già usato dalla chat e dalla voce.

Il lavoro si divide in due momenti:

```text
Preparazione della base, da ripetere quando cambiano le fonti:
Markdown e FAQ → catalogazione → chunking → embedding → PostgreSQL/pgvector

Ricerca, eseguita per ogni domanda:
domanda → embedding → ricerca vettoriale e testuale → fusione → passaggi e citazioni
```

La generazione di una sintesi con un LLM è predisposta nel codice. Nella configurazione
attualmente attiva la chiave del modello generativo è assente: il backend restituisce
estratti delle fonti, presentandoli come tali.

La nuova indicizzazione completa è terminata il 7 dicembre. La build attiva
`0938adc9efeddb43522e5703715b43383207f67326f2a806e787df16e32630a6` comprende il corpus ripulito,
con gli indici e i glossari rimossi dai chunk ordinari e la FAQ duplicata eliminata dal JSON.
Il recupero delle definizioni dalla raccolta separata richiede ancora un'integrazione dedicata.

## 2. Fonti e dimensioni della base

Le fonti sono i Markdown anonimizzati di [`assistente/documenti/`](assistente/documenti/)
e il file [`assistente/documenti/faq.json`](assistente/documenti/faq.json).
I documenti appartengono alle aree Auto e altri veicoli, Casa e famiglia, Vita e risparmio
e Previdenza. Questa fase parte dal testo già preparato: non esegue nuovamente la conversione
PDF o l'OCR. Le fonti sono montate nel container in sola lettura.

La nuova preparazione è `/output/preparazioni/9ea073596e901730`. I conteggi precedenti sono
conservati per rendere leggibile il cambiamento, senza confondere le due versioni del corpus.

| Elemento | Prima della pulizia | Build del 7 dicembre |
|---|---:|---:|
| Documenti Markdown | 138 | 138 |
| Record FAQ | 171 | 170 |
| Fonti complessive, contando ogni FAQ come fonte | 309 | 308 |
| Chunk dei documenti | 4.877 | 4.684 |
| Passaggi FAQ completi | 171 | 170 |
| Passaggi complessivi | 5.048 | 4.854 |
| Rappresentazioni ricercabili | 5.219 | 5.024 |

Ogni chunk documentale ha una rappresentazione vettoriale. Ogni FAQ ne ha due, quindi
le rappresentazioni attuali sono 4.684 + 170 × 2. Questo numero non coincide necessariamente con
quello dei vettori distinti nella cache: testi identici condividono il calcolo.

Il JSON corrente contiene 170 record con domande distinte. Nella versione precedente due record
avevano la stessa domanda e risposte simili. Il retrieval conserva comunque il raggruppamento
difensivo per domanda identica, normalizzando maiuscole/minuscole e spazi esterni.

## 3. Come funziona il chunking

Il chunker è un'implementazione Python dedicata ai Markdown del progetto, in
[`chunking.py`](rag/src/velaria_rag/chunking.py). Riconosce titoli, articoli, sezioni,
paragrafi, elenchi, tabelle e marcatori di pagina.

Il tipo documentale viene assegnato con regole sul nome del file e sull'area. È una
classificazione deterministica iniziale, da verificare insieme alla qualità dei chunk.
I livelli Markdown, da soli, non ricostruiscono sempre la gerarchia: alcuni file usano
lo stesso livello di titolo per sezione, argomento e garanzia.

| Tipo di contenuto | Regola implementata |
|---|---|
| Condizioni di assicurazione e regolamenti contrattuali | Riconoscimento di articoli e sezioni, con il contesto della sezione contrattuale. Gli articoli lunghi hanno un padre completo e più sottopassaggi. |
| DIP e DIP aggiuntivi | Ricostruzione di argomento e garanzia: coperture, esclusioni, limiti e altre sezioni restano distinguibili anche con titoli appiattiti. |
| Moduli, richieste e facsimili | Conservazione delle unità brevi; suddivisione di quelle lunghe secondo titoli e paragrafi. Le introduzioni che terminano con due punti rimangono con il gruppo seguente. |
| Previdenza, KID, informative privacy e promozioni | Suddivisione per titoli e sezioni tematiche; riconoscimento di alcuni punti numerati per privacy e promozioni. |
| Tabelle | Divisione per gruppi di righe, ripetendo intestazioni e note associate riconosciute. |
| FAQ | Conservazione della voce completa, con domanda e risposta collegate. |

Il processo segue questi passaggi:

1. Legge il Markdown e ricostruisce le unità logiche secondo il tipo documentale.
2. Conserva ogni unità completa come padre, con fonte, percorso dei titoli, articolo e righe.
3. Prepara i sottopassaggi e antepone il contesto: titolo del documento, prodotto ed edizione
   rilevati e percorso della sezione. Questo permette di interpretare anche un estratto breve.
4. Conta i token insieme al contesto e divide solo le unità troppo lunghe, rispettando per quanto
   possibile i confini di paragrafi, frasi, elenchi e righe tabellari.

Per i documenti il budget ordinario è di **1.024 token, compreso il contesto**. Il conteggio
usa il tokenizer di Qwen3-Embedding, con revisione fissata. Le unità lunghe vengono divise
prima per paragrafi, poi per frasi e, quando necessario, per parole.

Una riga tabellare indivisibile può superare il budget ordinario, fino a 3.072 token.
L'eccezione viene segnalata con `table_overflow`; oltre tale limite la preparazione fallisce
indicando la fonte. Nella preparazione completa precedente alla pulizia sono state registrate
tre eccezioni tabellari;
il massimo conteggio documentale è di 1.258 token.

Le FAQ sono conservate intere. Il massimo conteggio registrato per una voce FAQ è di
1.532 token. L'inferenza ha contesto di 4.096 token e usa `truncate=false`, così un input
eccessivo produce un errore anziché un taglio silenzioso.

Le sezioni riconosciute come indici o sommari sono escluse dall'embedding e le righe escluse
vengono riportate.
I marcatori `<!-- pagina N -->` diventano metadati: un articolo può attraversare più pagine
senza essere diviso al cambio pagina. Tutti i chunk documentali della preparazione completa
hanno un riferimento di pagina.

Il padre conserva l'unità logica completa. Il retrieval attuale restituisce i sottopassaggi:
l'espansione automatica al padre o ad articoli correlati è ancora da implementare.

### Pulizia dei documenti e glossario separato

Il team ha rimosso gli indici dai documenti ed estratto i glossari presenti in **24 documenti**,
per destinarli a una raccolta separata. Gli indici elencano titoli senza fornire il contenuto
degli articoli; le definizioni ripetute possono occupare più posizioni tra i risultati.
L'obiettivo è ridurre questi duplicati e lasciare ai chunk ordinari il contenuto delle clausole.
Il miglioramento della qualità deve ancora essere misurato.

La pulizia riguarda il testo destinato al retrieval e conserva i riferimenti alle pagine
originali. Le definizioni non vengono eliminate dalla base di conoscenza: verranno conservate
separatamente con **termine, definizione, prodotto, edizione, documento e pagina di origine**.
La nuova versione dei testi è integrata nella build del 7 dicembre; i 24 JSON delle definizioni
sono conservati in [`assistente/glossario/`](assistente/glossario/) e non sono ancora ricercabili.

La raccolta del glossario è prevista come struttura logica separata nello stesso PostgreSQL;
non richiede un altro motore di database. Il recupero del glossario e il suo inserimento nel
contesto dell'LLM non sono ancora implementati. Il flusso previsto è questo:

```mermaid
flowchart TB
    Q["Domanda utente e filtri"] --> R["Retrieval documenti e FAQ"]
    R --> C["Chunk pertinenti con fonti e pagine"]
    Q -.-> G["Ricerca nel glossario — prevista"]
    C -.-> G
    G -.-> D["Definizioni pertinenti per prodotto ed edizione"]
    C --> X["Contesto: domanda, chunk e definizioni in campi separati"]
    D -.-> X
    X -.-> L["LLM: sintesi configurabile"]
```

Le linee continue rappresentano il recupero dei passaggi già disponibile. Le linee tratteggiate
indicano il percorso previsto del glossario e la sintesi LLM, predisposta ma disattivata nella
configurazione verificata. Oggi la risposta è composta da estratti delle fonti.

Si selezioneranno le definizioni necessarie a interpretare **la domanda e i chunk recuperati**,
senza passare ogni volta l'intero glossario. Se un termine cambia significato tra prodotti o
edizioni, le definizioni manterranno il proprio ambito e la propria provenienza. All'LLM
arriveranno separatamente i passaggi che sostengono la risposta e le definizioni che aiutano
a comprenderli. Le clausole rimarranno la fonte per coperture, esclusioni, importi e limiti.

Questa funzione è distinta dalla riscrittura della query con sinonimi approvati: il testo della
definizione entra nel contesto della risposta. Termini diversi, come `franchigia` e `scoperto`,
non vanno unificati come se fossero sinonimi.

## 4. Metadati e provenienza

Le fonti e i passaggi hanno identificativi deterministici e hash del contenuto. Sono conservati
percorso della fonte, tipo, area, prodotti rilevati, edizione quando presente, sezione,
articolo quando riconosciuto, pagine, righe, numero di token e collegamento all'unità padre.
Le FAQ mantengono anche identificativo, categorie e provenienza del JSON.

Prodotto ed edizione vengono rilevati inizialmente nella parte di testa dei documenti.
I suffissi dei nomi, come `_2` e `_3`, non vengono interpretati come edizioni. Le correzioni
manuali si possono registrare in [`rag/config/fonti.json`](rag/config/fonti.json).

**La catalogazione richiede ancora una validazione sistematica.** I metadati automatici sono
marcati `da_verificare`. I filtri SQL confrontano i valori salvati: non certificano che questi
siano corretti o revisionati. Una fonte con edizione nulla non corrisponde a un filtro di
edizione. I campi `valid_from` e `valid_to` sono predisposti, ma non costituiscono ancora
un filtro temporale operativo o una gestione dell'edizione attualmente in vendita.

Le citazioni usano i percorsi già previsti dal sito, per esempio:

```text
/faq/che-cosa-e-la-franchigia
/documenti/auto_e_altri_veicoli/condizioni_di_assicurazione_auto#pagina-38
```

## 5. Embedding e trattamento delle FAQ

Il modello usato è **Qwen3-Embedding 0.6B**, nella versione **Q8_0** servita da Ollama.
I vettori hanno 1.024 dimensioni e vengono normalizzati. Per ogni domanda utente si calcola
un nuovo embedding con un'istruzione di retrieval; gli embedding delle fonti vengono
calcolati durante l'ingestion e conservati.

Per ogni FAQ vengono indicizzati:

1. la domanda, con il contesto di prodotto disponibile;
2. la domanda insieme alla risposta completa.

La prima rappresentazione favorisce il confronto con domande simili. La seconda mantiene
ricercabili dettagli presenti soltanto nella risposta. Entrambe rimandano allo stesso
passaggio FAQ completo, senza creare due risposte indipendenti.

Nel ranking testuale la domanda FAQ riceve il peso del campo di contesto. In fase di fusione,
le due rappresentazioni contribuiscono con il miglior posizionamento semantico: il loro
contributo non viene sommato due volte.

## 6. PostgreSQL, ricerca esatta e ricerca ibrida

PostgreSQL conserva la knowledge base nello schema `kb`; pgvector conserva e confronta gli
embedding. Le tabelle principali sono `builds`, `sources`, `parents`, `passages`,
`embedding_cache`, `representations` e `state`.

Per lo sviluppo è stato avviato un PostgreSQL dedicato, con un volume Docker proprio.
Il riuso dell'istanza PostgreSQL dell'applicazione è configurabile tramite `RAG_DATABASE`,
ma richiede di predisporre pgvector e un database/ruolo appropriati sul server interessato.

La ricerca vettoriale è **esatta**: ordina secondo la distanza coseno rispetto ai vettori
ammessi dai filtri. Al momento non sono stati creati indici HNSW o IVFFlat. La necessità
di un indice approssimato verrà valutata sulla base di tempi e carico effettivi.

La componente testuale usa il full-text search italiano di PostgreSQL, un indice GIN e
`ts_rank_cd`, con normalizzazione rispetto alla lunghezza. Non è BM25. La domanda viene
normalizzata in termini lessicali, combinati in OR per recuperare candidati.

Nel file Compose base, in modalità `hybrid` si recuperano fino a 40 candidati per ciascuno dei tre canali:
domande FAQ, contenuti completi/documentali e ricerca testuale. Le graduatorie vengono
combinate con **Reciprocal Rank Fusion**, con costante 60. Il contributo semantico ha peso 1;
quello testuale ha peso iniziale 0,25, configurabile con `RAG_TEXT_WEIGHT`.

Il limite predefinito dei risultati è 8. `RAG_CANDIDATES` controlla il pool per canale,
mentre `limit` controlla quante evidenze finali vengono restituite. I punteggi RRF esprimono
un ordinamento, non una probabilità di correttezza.

```mermaid
flowchart LR
    Q[Domanda] --> V[FAQ e documenti: ricerca vettoriale esatta]
    Q --> T[Full-text italiano: ts_rank_cd]
    V --> R[Fusione RRF e deduplicazione]
    T --> R
    R --> H[8 evidenze con fonti e citazioni]
```

Il ranking testuale nativo e la fusione vengono misurati sul golden set. Non è presente
un cross-encoder nel percorso attuale; i risultati del confronto c40/c80 sono riassunti
nella [guida alla valutazione](evaluation/retrieval/README.md).

## 7. Build, cache e riproducibilità

`prepara` genera `manifest.json`, `chunks.jsonl`, `parents.jsonl` e `report.json`, in una
cartella identificata da hash. Il manifest registra fonti, metadati, configurazione,
hash dell'implementazione del parser/chunker e revisione del tokenizer.

`indicizza` aggiunge l'identità del modello Ollama, comprensiva del digest effettivo, e usa
una cache basata su modello e hash del testo. Ogni batch completato viene salvato: un comando
interrotto può riprendere riusando i calcoli già disponibili.

La nuova build rimane separata da quella attiva. Dopo il controllo dei conteggi di passaggi
e rappresentazioni, il puntatore viene aggiornato in una transazione. Questa attivazione
verifica la completezza strutturale; non include ancora una valutazione automatica della
qualità su un golden set come condizione di rilascio.

## 8. API: cosa restituiscono e come provarle

L'API locale è disponibile su <http://localhost:8001/docs>.

| Endpoint | Funzione |
|---|---|
| `GET /salute` | Mostra disponibilità, build attiva, conteggi e attivazione della generazione. |
| `POST /retrieval` | Restituisce i passaggi recuperati, con testo, contesto, metadati, punteggi, citazioni e tempi. |
| `POST /turno` | Esegue la ricerca e restituisce stati e risposta tramite Server-Sent Events, secondo il contratto di chat e voce. |

Body verificato per `POST /retrieval`:

```json
{
  "question": "Che cosa significa franchigia?",
  "mode": "hybrid",
  "limit": 5
}
```

La richiesta sulla build completa ha restituito cinque risultati, con la FAQ sulla franchigia
al primo posto. In una prova del 26 novembre sono stati misurati circa 843 ms per l'embedding
della domanda e 168 ms per la ricerca, per un totale di circa un secondo. Sono misure locali
di una singola richiesta, influenzate anche dal caricamento del modello e dal carico della macchina.

I modi disponibili sono `text`, `vector` e `hybrid`. I filtri opzionali sono `area`, `product`,
`edition` e `kind`; si applicano come vincoli SQL. I campi non usati vanno omessi o impostati
a `null`. Un valore come `"edition": "string"`, lasciato nell'esempio di Swagger, viene
interpretato letteralmente e può escludere tutti i risultati.

I risultati sono nell'array `hits`. `/retrieval` restituisce i candidati e non applica la
soglia di sufficienza delle fonti usata da `/turno`.

Per provare il turno completo:

```json
{
  "messaggio": "Che cosa significa franchigia?",
  "sessione": "prova",
  "canale": "chat",
  "lingua": "it"
}
```

Attualmente `/turno` seleziona le fonti con similarità almeno 0,5 e restituisce fino a tre
estratti per la chat o uno per il canale vocale. La soglia è iniziale e deve essere calibrata.
Le risposte documentali mantengono confidenza `bassa`. Senza fonti sopra soglia viene chiesta
una precisazione. In modalità estrattiva il contenuto delle fonti resta in italiano anche
quando il canale richiede l'inglese.

Configurando `RAG_LLM_KEY`, `RAG_LLM_URL` e `RAG_LLM_MODEL` si abilita una sintesi tramite
un endpoint Chat Completions; il default predisposto è Gemini con `gemini-3.5-flash-lite`
e URL `https://generativelanguage.googleapis.com/v1beta/openai`. Il RAG eredita
`GEMINI_API_KEY` e `GEMINI_MODELLO`, usati anche dal back office, quando i corrispondenti
`RAG_LLM_KEY` e `RAG_LLM_MODEL` sono vuoti. I segnaposto locali non abilitano la generazione.
Per caricare la configurazione condivisa usare `--env-file rag/.env` seguito da
`--env-file segreti_velaria/google.txt` nei comandi Compose del RAG.
Il codice controlla JSON, identificativi delle fonti citate e numeri scritti in cifre presenti
nelle fonti selezionate. Tali controlli non equivalgono a una verifica semantica completa.
La generazione esterna non è attiva nella configurazione verificata.

## 9. Container e collegamento al sito

Il progetto Docker Compose è definito in [`rag/compose.yaml`](rag/compose.yaml).
Durante il normale utilizzo rimangono attivi API, PostgreSQL/pgvector e Ollama. Il servizio
di indicizzazione termina dopo il completamento; un altro servizio permette di lanciare
manualmente preparazione, indicizzazione e valutazione. Dati, cache, modelli e risultati
sono conservati in volumi persistenti.

Per controllare lo stato dalla radice del repository:

```bash
docker compose -f rag/compose.yaml ps -a
docker compose -f rag/compose.yaml logs --tail 20 indicizzazione
docker compose -f rag/compose.yaml run --rm --no-deps ingestion velaria-rag stato
```

Il sito ha un client che usa lo stesso contratto `/turno`. Il suo Compose standard permette
ora di impostare `ASSISTENTE_API_URL`; il valore predefinito resta la finta API. L'overlay
[`rag/compose.sito.yaml`](rag/compose.sito.yaml) permette al backend di unirsi alla rete del sito.
Il collegamento e il deploy sulla VPS devono essere eseguiti come passaggi successivi.

## 10. Verifiche e limiti dei risultati

Durante l'implementazione sono passati 17 test: chunking, conservazione dei collegamenti,
tabelle, raggruppamento delle FAQ, contratto API, controlli sulla generazione, cache, filtri
e attivazione delle build. I test SQL hanno usato PostgreSQL/pgvector reale e database
temporanei dedicati. È stato eseguito anche il controllo statico con Ruff.

È disponibile un set iniziale di sei domande in
[`rag/config/valutazione.jsonl`](rag/config/valutazione.jsonl). Sul campione con tutte le FAQ
e due documenti pilota, la valutazione finale ha recuperato la fonte attesa nei primi otto
risultati in 5 casi su 6 con il testuale e in 6 casi su 6 con vettoriale e ibrido.
Queste domande sono state usate anche per individuare correzioni: il risultato è uno smoke
test, non un benchmark indipendente. Non misura la qualità complessiva della build completa.

Sulla build completa è stata verificata una richiesta reale sulla franchigia. In precedenza
sono stati verificati anche il recupero dal DIP, il filtro di prodotto/edizione, il modulo,
le citazioni e l'astensione su una domanda fuori dominio. Queste prove non sostituiscono
una revisione dei chunk e una valutazione più ampia.

### Golden set preparato dal team

Il golden set **versione 0.3** contiene **163 casi**, divisi in **98 di sviluppo e 65 di test**.
Ogni caso registra domanda, intento, esito atteso, risposta di riferimento e fonti. Comprende
domande con risposta, casi senza fonti sufficienti, richieste di login e passaggio all'operatore;
sei clienti fittizi permettono di verificare anche i percorsi che dipendono dai dati personali.
Questi dati di prova rimangono separati dalla knowledge base pubblica.

Lo script del golden set controlla struttura, riferimenti, citazioni, pagine e coerenza dei dati
fittizi. La verifica automatica non certifica la correttezza delle risposte attese: i casi
richiedono ancora revisione umana. I file sono ora versionati in
[`evaluation/golden_set/`](evaluation/golden_set/README.md). Il controllo del 7 dicembre passa
senza errori e segnala 54 citazioni ripetute fra documenti. La valutazione del retrieval usa
soltanto i casi pubblici dello sviluppo; non è una valutazione completa dell'assistente.

Le fonti documentali sono espresse come citazione, documento e pagina, senza dipendere dagli ID
dei chunk: si potranno quindi confrontare strategie di chunking diverse. Dopo la pulizia e
l'estrazione del glossario occorrerà ricontrollare i riferimenti interessati e distinguere
l'evidenza contenuta nelle clausole dalle definizioni fornite come contesto ausiliario.

I casi di sviluppo serviranno per scegliere chunking, pesi e soglie. I casi di test resteranno
riservati alla valutazione. Il piccolo smoke test di sei domande descritto sopra è una verifica
precedente e distinta da questo golden set.

### Valutazione del retrieval

Il comando `valuta-golden` seleziona 58 casi pubblici di sviluppo con risposta attesa e 10
senza fonte. Confronta testuale, vettoriale e ibrido, misurando Hit@k, recall delle evidenze,
MRR@8, copertura completa e tempi. I negativi rimangono separati; non viene generata una
risposta del chatbot. Il test riservato resta intatto e i casi sono ancora in bozza.

Il matcher v2 verifica le citazioni nel corpo, fra parti adiacenti dello stesso padre e nelle
intestazioni effettivamente presenti nella fonte, nella pagina e nel contesto del risultato.
`rivaluta-golden` ricalcola le metriche sugli stessi hit senza ripetere il retrieval.
`confronta-ranking` confronta pesi RRF e pool di candidati conservando il medesimo input.

| Configurazione di sviluppo | Hit@8 | Recall evidenze@8 | Tutte le evidenze@8 |
|---|---:|---:|---:|
| Ibrido, c40, peso testuale 0,25 | 30/58 | 46,55% | 24/58 |
| Ibrido, c80, peso testuale 0,25 | 31/58 | 48,28% | 25/58 |

Nel pool c80 sono presenti tutte le evidenze per 45/58 casi, mentre nei primi otto soltanto
per 25/58. L'audit delle 71 evidenze le ritrova nel corpo o nelle intestazioni: su questo
campione il basso recupero non dimostra che il testo sia stato perso durante il chunking.
La revisione di prodotto/edizione segnala 11 esclusioni da valutare senza ricavare metadati
dalle risposte attese. Il giudizio opzionale Ragas riguarda soltanto i contesti già recuperati
ed esige un modello giudice configurato separatamente.

Il reranker Qwen su CPU è stato scartato per la latenza: circa 10–12 minuti per 80 candidati,
con campagna interrotta a 20/68 casi. La valutazione incompleta non consente conclusioni
sulla qualità; codice, configurazione e dipendenze sperimentali sono stati rimossi.
La baseline mantiene embedding Qwen3, PostgreSQL/pgvector e fusione RRF.

Comandi, limiti delle misure, risultati e revisione dei metadati sono nella
[guida alla valutazione](evaluation/retrieval/README.md). Gli output completi e i resoconti
storici restano in `evaluation/runs/`, esclusa da Git. Nessun dato del gestionale è stato
aggiunto alla knowledge base pubblica.

## 11. Allineamento della relazione e lavoro successivo

La relazione è stata aggiornata nel capitolo
[`Knowledge Base and Data Preparation`](docs/relazione/chapters/knowledge-base.tex), con le regole
di chunking, la pulizia dei documenti, l'indicizzazione attuale e una breve sezione sul golden set.
Lo schema [`rag-glossary-context.tex`](docs/relazione/figures/rag-glossary-context.tex) mostra il
contributo separato di chunk e definizioni. Le figure dell'architettura usano ora PostgreSQL/pgvector.

| Argomento | Stato da descrivere |
|---|---|
| Motore della knowledge base | PostgreSQL/pgvector con full-text italiano e ricerca vettoriale esatta; testo e figure attive della relazione sono stati allineati. |
| Chunking | Parser e chunker Python sui Markdown già disponibili; Docling HybridChunker non è usato in questa baseline. |
| FAQ | Voce completa con due rappresentazioni ricercabili e raggruppamento per domanda identica. |
| Edizioni e validità | Metadati iniziali e filtri espliciti; catalogazione autorevole e selezione automatica dell'edizione contrattuale ancora da completare. |
| Reranking | Rimosso dopo la prova CPU; la baseline usa la fusione RRF. |
| Risposte | Modalità estrattiva attiva; sintesi LLM predisposta ma non attivata o validata in questa fase. |
| Glossario | Estratto dai 24 documenti; raccolta separata, lookup e passaggio delle definizioni all'LLM da implementare. |
| Valutazione | Benchmark del retrieval sui casi pubblici di sviluppo, export Ragas e giudice opzionale dei contesti; revisione umana, test riservato e calibrazione ancora da completare. |
| Aggiornamenti della base | Build separate, cache e cambio atomico del puntatore; pianificazione degli aggiornamenti e accettazione automatica per qualità ancora future. |
| Orchestrazione e dati personali | Gestionale con API cliente/operatore e audit disponibile separatamente; login del sito, orchestrazione e chat ancora da collegare. |

Il consolidamento richiede di integrare il recupero del glossario separato e verificare metadati,
chunk e risposte di riferimento del golden set. Le misure preliminari di retrieval sui casi di
sviluppo permettono ora di individuare gli errori; il contributo del glossario richiederà una
prova successiva sulla stessa base di confronto. Generazione e applicazione andranno
collegati e valutati aggiornando la relazione sulla base
di implementazioni e misure effettive.
