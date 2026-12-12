CREATE SCHEMA IF NOT EXISTS gestionale;

CREATE TABLE IF NOT EXISTS gestionale.versione_schema (
    versione INTEGER PRIMARY KEY CHECK (versione = 1),
    checksum TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS gestionale.dataset (
    singleton BOOLEAN PRIMARY KEY DEFAULT true CHECK (singleton),
    sha256 TEXT NOT NULL,
    data_riferimento DATE NOT NULL,
    importato_il TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS gestionale.clienti (
    id TEXT PRIMARY KEY,
    nome TEXT NOT NULL,
    cognome TEXT NOT NULL,
    email TEXT NOT NULL,
    telefono TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS gestionale.identita (
    issuer TEXT NOT NULL,
    subject TEXT NOT NULL,
    cliente_id TEXT NOT NULL REFERENCES gestionale.clienti(id),
    PRIMARY KEY (issuer, subject)
);

CREATE TABLE IF NOT EXISTS gestionale.polizze (
    numero TEXT PRIMARY KEY,
    cliente_id TEXT NOT NULL REFERENCES gestionale.clienti(id),
    prodotto_codice TEXT NOT NULL,
    prodotto TEXT NOT NULL,
    edizione TEXT,
    area TEXT NOT NULL,
    stato TEXT NOT NULL CHECK (stato IN ('attiva', 'scaduta', 'sospesa per mancato pagamento')),
    decorrenza DATE NOT NULL,
    scadenza DATE NOT NULL CHECK (scadenza > decorrenza),
    premio_annuo_euro NUMERIC(14,2) NOT NULL CHECK (premio_annuo_euro >= 0),
    frazionamento TEXT NOT NULL,
    oggetto JSONB NOT NULL CHECK (jsonb_typeof(oggetto) = 'object'),
    pagamento JSONB NOT NULL CHECK (jsonb_typeof(pagamento) = 'object'),
    dettagli JSONB NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS polizze_cliente ON gestionale.polizze(cliente_id);

CREATE TABLE IF NOT EXISTS gestionale.garanzie (
    polizza_numero TEXT NOT NULL REFERENCES gestionale.polizze(numero) ON DELETE CASCADE,
    posizione INTEGER NOT NULL CHECK (posizione >= 0),
    nome TEXT NOT NULL,
    parametri JSONB NOT NULL CHECK (jsonb_typeof(parametri) = 'object'),
    PRIMARY KEY (polizza_numero, posizione)
);

CREATE TABLE IF NOT EXISTS gestionale.rate (
    polizza_numero TEXT NOT NULL REFERENCES gestionale.polizze(numero) ON DELETE CASCADE,
    posizione INTEGER NOT NULL CHECK (posizione >= 0),
    scadenza DATE NOT NULL,
    importo_euro NUMERIC(14,2) NOT NULL CHECK (importo_euro >= 0),
    stato TEXT NOT NULL CHECK (stato IN ('pagata', 'da pagare', 'non pagata', 'scaduta', 'annullata')),
    PRIMARY KEY (polizza_numero, posizione)
);

CREATE TABLE IF NOT EXISTS gestionale.sinistri (
    numero TEXT PRIMARY KEY,
    polizza_numero TEXT NOT NULL REFERENCES gestionale.polizze(numero) ON DELETE CASCADE,
    data_evento DATE NOT NULL,
    aperto_il DATE NOT NULL CHECK (aperto_il >= data_evento),
    garanzia TEXT NOT NULL,
    stato TEXT NOT NULL,
    descrizione TEXT NOT NULL,
    referente TEXT NOT NULL,
    telefono_referente TEXT NOT NULL,
    motivo TEXT,
    importo_liquidato_euro NUMERIC(14,2) CHECK (importo_liquidato_euro >= 0),
    liquidato_il DATE CHECK (liquidato_il >= aperto_il),
    note_interne TEXT,
    riserva_euro NUMERIC(14,2)
);
CREATE INDEX IF NOT EXISTS sinistri_polizza ON gestionale.sinistri(polizza_numero);

CREATE TABLE IF NOT EXISTS gestionale.fonti_polizza (
    polizza_numero TEXT NOT NULL REFERENCES gestionale.polizze(numero) ON DELETE CASCADE,
    source_id TEXT NOT NULL CHECK (source_id LIKE 'doc:%'),
    PRIMARY KEY (polizza_numero, source_id)
);
