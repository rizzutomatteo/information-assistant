# Information Assistant

- Sito Velaria con chat, accesso, FAQ e assistente vocale. [Guida dell’applicazione](assistente/README.md)
- Backend RAG con chunking per tipo, Qwen3 e PostgreSQL/pgvector. [Avvio e comandi](rag/README.md)
- Back office dell’assicuratore: conversazioni Gmail, risposte automatiche, invio supervisionato e appuntamenti. [Avvio e configurazione](backoffice/README.md)
- Gestionale assicurativo simulato, con API per clienti e operatori. [Avvio e prove](gestionale/README.md)
- Schermata clienti del gestionale: <http://localhost:8005/gestionale>, con anagrafiche, consultazione e apertura dei sinistri collegati alle polizze.
- Portale clienti collegato al gestionale: accesso, “I miei prodotti” e chat su polizze, rate e sinistri personali. [Chat Docker e test](assistente/README.md#chat-front-office-collegata-al-gestionale-e-al-rag)
- Confronto tra Docling, PyMuPDF, Marker e MinerU, con script, requisiti e risultati. [Guida al preprocessing](preprocessing/vecchi/README.md)
- Relazione di progetto con capitoli, figure e bibliografia. [Sorgente LaTeX](docs/relazione/CSD_2026-27_InformationAssistant.tex)
- Valutazione comparativa dei chatbot assicurativi. [Stato dell’arte](docs/ricerca/state_of_art.md)

## Credenziali locali del prototipo

La cartella locale `segreti_velaria/` è esclusa da Git e dal contesto Docker della radice.
Gli attuali contesti di build dei singoli servizi sono cartelle separate e non la includono.
`google.txt` raccoglie la configurazione LLM (`RAG_LLM_*` per la chat e `GEMINI_API_KEY`
per il back office) e il client OAuth Google (`GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`).
Chat RAG e back office usano entrambi Gemini: compilando `GEMINI_API_KEY` e `GEMINI_MODELLO`
si possono riusare chiave e modello. `RAG_LLM_KEY` e `RAG_LLM_MODEL`, se vuoti, ereditano i valori
Gemini; se compilati, valgono soltanto per la chat. L'endpoint RAG predefinito è quello
compatibile con Chat Completions di Google. I segnaposto fittizi non abilitano chiamate LLM.

`token_google.json` contiene un esempio fittizio di token OAuth, già scaduto, nel formato
richiesto dal back office. Non autentica alcun account: il token valido si ottiene con
l'accesso Google dell'account di test. Non va generato o inventato a mano. Il solo API key di
Gemini non concede accesso a Gmail o Calendar.

Questi file hanno permessi `0600` e la cartella `0700`. Il back office Docker monta la cartella
a runtime e riconosce i valori fittizi, senza usarli per chiamare Google o Gemini.
Il codice di `feat/backoffice` è stato importato con un'integrazione squash, conservando portale,
gestionale e configurazioni locali.

Per avviare back office e collegamento dal sito, con il gestionale già disponibile:

```bash
python3 backoffice/avvia.py avvia
```

Il launcher esegue soltanto comandi Docker Compose. Il sito resta su <http://localhost:8002>:
**Area operatore** apre <http://localhost:8005>. Accesso demo `operatore` /
`VelariaOperatore2026!`, distinto dal login clienti. Con chiavi fittizie sono già utilizzabili
accesso e consultazione del gestionale; LLM, Gmail e Calendar richiedono credenziali reali.

## Compilare la relazione

Con una distribuzione LaTeX e `latexmk` installati, eseguire il comando dalla radice del repository.

```bash
latexmk -cd -pdf docs/relazione/CSD_2026-27_InformationAssistant.tex
```
