ALTER TABLE gestionale.clienti ADD COLUMN revisione INTEGER NOT NULL DEFAULT 1
    CHECK (revisione >= 1);

ALTER TABLE gestionale.audit_operatori DROP CONSTRAINT audit_operatori_operazione_check;
ALTER TABLE gestionale.audit_operatori ADD CONSTRAINT audit_operatori_operazione_check
CHECK (operazione IN (
    'cerca_clienti', 'elenca_polizze', 'dettaglio_polizza', 'rate', 'sinistri',
    'cerca_cliente_email', 'dettaglio_cliente', 'crea_cliente', 'modifica_cliente'
));
ALTER TABLE gestionale.audit_operatori DROP CONSTRAINT audit_operatori_esito_http_check;
ALTER TABLE gestionale.audit_operatori ADD CONSTRAINT audit_operatori_esito_http_check
    CHECK (esito_http IN (200, 201, 404));
