# Back office: posta e calendario dell'assicuratore (prototipo)

Componente di back office: solo il ruolo **assicuratore** può usarlo.
L'assistente legge la posta dell'agenzia su Gmail, la smista con Gemini e prepara
**bozze** di risposta e appuntamenti **provvisori** su Google Calendar.
Niente viene inviato da solo: l'assicuratore controlla e approva.

## Cosa fa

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

## Configurazione

1. Crea fuori dal repository la cartella `Desktop\segreti_velaria`. In alternativa usa la
   variabile d'ambiente `VELARIA_SEGRETI` con un altro percorso.
2. Copia lì i file da `esempi/`:
   - `google.txt.esempio` → `google.txt`, con le chiavi vere;
   - `clienti_demo.esempio.json` → `clienti_demo.json`, con l'indirizzo del cliente di prova.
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

## Da fare

- Presidio al posto delle espressioni regolari.
- Orari configurabili.
- Versione ad agenti, con le funzioni come strumenti di Gemini.
- Pagina web.
- Collegamento al gestionale al posto di `clienti_demo.json`.
