ALTER TABLE gestionale.audit_operatori DROP CONSTRAINT audit_operatori_operazione_check;
ALTER TABLE gestionale.audit_operatori ADD CONSTRAINT audit_operatori_operazione_check
CHECK (operazione IN (
    'cerca_clienti', 'elenca_polizze', 'dettaglio_polizza', 'rate', 'sinistri',
    'cerca_cliente_email', 'dettaglio_cliente', 'crea_cliente', 'modifica_cliente', 'crea_sinistro'
));
ALTER TABLE gestionale.audit_operatori ADD COLUMN sinistro_numero TEXT;
