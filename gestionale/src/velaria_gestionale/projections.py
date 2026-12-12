"""Proiezioni con campi consentiti: i JSON interni non passano direttamente alle API."""

from .models import Coverage, PolicyExtras, PublicObject, PublicPayment

SUMMARY_FIELDS = (
    "numero",
    "prodotto_codice",
    "prodotto",
    "edizione",
    "area",
    "stato",
    "decorrenza",
    "scadenza",
)


def masked(value, visible=3):
    if not value:
        return None
    value = "".join(str(value).split())
    return "*" * max(3, len(value) - visible) + value[-visible:]


def object_public(value):
    return PublicObject(
        tipo=value["tipo"],
        descrizione=value.get("descrizione"),
        targa_mascherata=masked(value.get("targa")),
        indirizzo_mascherato="***" if value.get("indirizzo") else None,
        assicurato=value.get("assicurato"),
    )


def payment_public(value):
    def last4(key):
        text = value.get(key)
        return "".join(text.split())[-4:] if text else None

    return PublicPayment(
        metodo=value["metodo"], iban_ultime4=last4("iban"), carta_ultime4=last4("numero_carta")
    )


def summary(row):
    return {**{key: row[key] for key in SUMMARY_FIELDS}, "oggetto": object_public(row["oggetto"])}


def coverage_public(row):
    # Anche un eventuale campo interno aggiunto al JSON in seguito viene escluso.
    allowed = set(Coverage.model_fields) - {"nome"}
    value = Coverage.model_validate(
        {"nome": row["nome"], **{k: v for k, v in row["parametri"].items() if k in allowed}}
    )
    return {
        "nome": value.nome,
        "parametri": value.model_dump(mode="json", exclude_none=True, exclude={"nome"}),
    }


def extras_public(value):
    return PolicyExtras.model_validate(
        {k: v for k, v in value.items() if k in PolicyExtras.model_fields}
    )
