"""Decisione di pertinenza separata dalla generazione della risposta."""

CATEGORIE_RISPONDIBILI = frozenset({"appuntamento", "richiesta_assicurativa"})
CATEGORIE_ESCLUSE = frozenset({"spam", "pubblicita", "non_pertinente"})
VERSIONE_FILTRO = 1


def risposta_consentita(anteprima):
    return (
        bool(anteprima)
        and anteprima.get("analisi", {}).get("categoria") in CATEGORIE_RISPONDIBILI
        and anteprima.get("risposta_necessaria", True)
    )
