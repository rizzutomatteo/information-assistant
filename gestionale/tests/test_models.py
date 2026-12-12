import json
from decimal import Decimal

import pytest
from pydantic import ValidationError

from velaria_gestionale.models import Dataset
from velaria_gestionale.seed import counts, load_dataset


def test_original_golden_is_supported_without_loss(seed_path):
    dataset, checksum = load_dataset(seed_path)
    assert counts(dataset) == {
        "clienti": 6,
        "polizze": 9,
        "garanzie": 26,
        "rate": 26,
        "sinistri": 3,
    }
    assert str(dataset.data_riferimento) == "2026-11-24"
    assert len(checksum) == 64
    policies = [p for c in dataset.clienti for p in c.polizze]
    suspended = next(p for p in policies if p.stato.startswith("sospesa"))
    assert suspended.sospesa_dal == "2026-10-30 ore 24"
    assert len(suspended.tentativi_addebito_falliti) == 3
    assert any(p.edizione is None for p in policies)
    assert dataset.clienti[0].polizze[0].premio_annuo_euro == Decimal("633.80")
    assert dataset.clienti[0].polizze[0].model_dump(mode="json")["premio_annuo_euro"] == "633.80"


def test_duplicate_contracts_rejected(seed_path):
    raw = json.loads(seed_path.read_text())
    raw["clienti"][1]["polizze"][0]["numero"] = raw["clienti"][0]["polizze"][0]["numero"]
    with pytest.raises(ValidationError, match="polizze"):
        Dataset.model_validate(raw)


def test_unknown_fields_and_imprecise_money_rejected(seed_path):
    raw = json.loads(seed_path.read_text())
    raw["clienti"][0]["polizze"][0]["premio_annuo_euro"] = "633.801"
    with pytest.raises(ValidationError, match="decimal_max_places"):
        Dataset.model_validate(raw)
    raw["clienti"][0]["polizze"][0]["premio_annuo_euro"] = "633.80"
    raw["clienti"][0]["polizze"][0]["campo_sconosciuto"] = "test"
    with pytest.raises(ValidationError, match="extra_forbidden"):
        Dataset.model_validate(raw)
