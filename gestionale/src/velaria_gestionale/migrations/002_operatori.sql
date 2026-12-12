-- La versione 1 resta immutata per aggiornare i database già installati.
ALTER TABLE gestionale.versione_schema DROP CONSTRAINT versione_schema_versione_check;
ALTER TABLE gestionale.versione_schema ADD CONSTRAINT versione_schema_versione_check
    CHECK (versione >= 1);

CREATE TABLE gestionale.operatori (
    issuer TEXT NOT NULL,
    subject TEXT NOT NULL CHECK (subject ~ '^op-[A-Za-z0-9._-]{1,60}$'),
    nome TEXT NOT NULL CHECK (length(nome) BETWEEN 1 AND 120),
    attivo BOOLEAN NOT NULL DEFAULT true,
    creato_il TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (issuer, subject)
);

CREATE TABLE gestionale.audit_operatori (
    id UUID PRIMARY KEY,
    registrato_il TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    issuer TEXT NOT NULL,
    subject TEXT NOT NULL,
    operazione TEXT NOT NULL CHECK (operazione IN (
        'cerca_clienti', 'elenca_polizze', 'dettaglio_polizza', 'rate', 'sinistri'
    )),
    -- Senza FK ai clienti: conserviamo anche i tentativi verso risorse inesistenti
    -- e il registro sopravvive alla sostituzione esplicita del seed.
    cliente_id TEXT,
    polizza_numero TEXT,
    esito_http INTEGER NOT NULL CHECK (esito_http IN (200, 404)),
    FOREIGN KEY (issuer, subject) REFERENCES gestionale.operatori(issuer, subject)
);
CREATE INDEX audit_operatore_data ON gestionale.audit_operatori(issuer, subject, registrato_il);
CREATE INDEX audit_cliente_data ON gestionale.audit_operatori(cliente_id, registrato_il);
