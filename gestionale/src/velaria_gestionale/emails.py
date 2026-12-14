"""Email dell'anagrafica: confronto esatto, normalizzato, senza inferenze sui provider."""

import re

PATTERN = r'[^\s@<>"]+@[^\s@<>"]+\.[^\s@<>"]+'


def normalize_email(value: str) -> str:
    email = value.strip().lower()
    if len(email) > 254 or not re.fullmatch(PATTERN, email):
        raise ValueError("Indirizzo email non valido")
    return email


def customer_email(value: str, customer_id: str) -> str:
    # Il seed storico contiene segnaposto ripetuti. Il file originale resta immutato.
    if value.strip().lower() in ("", "[email]"):
        value = f"{customer_id}@clienti.velaria.example"
    return normalize_email(value)
