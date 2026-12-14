-- Convertiamo soltanto i segnaposto storici, senza toccare email reali con duplicati.
UPDATE gestionale.clienti
SET email = lower(btrim(id)) || '@clienti.velaria.example'
WHERE lower(btrim(email)) IN ('', '[email]');

UPDATE gestionale.clienti SET email = lower(btrim(email));

-- Con duplicati reali la migrazione fallisce e l'intera transazione torna indietro.
CREATE UNIQUE INDEX clienti_email_unica ON gestionale.clienti (lower(btrim(email)));
ALTER TABLE gestionale.clienti ADD CONSTRAINT clienti_email_formato CHECK (
    length(btrim(email)) <= 254 AND
    btrim(email) ~ '^[^[:space:]@<>"]+@[^[:space:]@<>"]+\.[^[:space:]@<>"]+$'
);

ALTER TABLE gestionale.audit_operatori DROP CONSTRAINT audit_operatori_operazione_check;
ALTER TABLE gestionale.audit_operatori ADD CONSTRAINT audit_operatori_operazione_check
CHECK (operazione IN (
    'cerca_clienti', 'elenca_polizze', 'dettaglio_polizza', 'rate', 'sinistri',
    'cerca_cliente_email'
));
