import json
import re
from pathlib import Path

from .types import Source, digest

AREAS = {"auto_e_altri_veicoli", "casa_e_famiglia", "vita_e_risparmio", "previdenza"}
PRODUCTS = (
    "Velaria Auto",
    "Velaria Moto",
    "Velaria Furgoni&Van",
    "Velaria Altri Veicoli",
    "Velaria Natanti",
    "Velaria Monopattini Elettrici",
    "Casa Velaria",
    "Mutuo Velaria",
    "Velaria Viaggi",
    "Assicurazione Vita Velaria",
    "Previdente formula su misura",
    "Piano Risparmio Velaria",
    "Pensione Integrativa Velaria",
)
PAGE = re.compile(r"<!--\s*pagina\s+(\d+)\s*-->", re.I)


def document_type(name: str, area: str) -> str:
    if name.startswith("dip_aggiuntivo"):
        return "dip_aggiuntivo"
    if name.startswith("dip_"):
        return "dip"
    if "kid_" in name:
        return "kid"
    if "privacy" in name or "trattamento_dati" in name or "oblio" in name:
        return "privacy"
    if name.startswith(("condizioni_", "regolamento")) and not any(
        x in name for x in ("premio", "promozion", "cashback")
    ):
        return "cga"
    if any(x in name for x in ("premio", "promozion", "cashback")):
        return "promozione"
    if name.startswith(
        (
            "modulo",
            "modello",
            "fac_simile",
            "richiesta",
            "formulario",
            "mandato",
            "bozza",
            "allegato",
            "dichiarazioni",
            "autorizzazione",
        )
    ):
        return "modulo"
    return "previdenza" if area == "previdenza" else "altro"


def detect_products(text: str) -> list[str]:
    return [p for p in PRODUCTS if p.casefold() in text.casefold()]


def metadata(text: str, path: Path) -> dict:
    head = "\n".join(text.splitlines()[:80])
    products = detect_products(head)
    edition = re.search(r"\bed(?:izione)?\.?\s*[:.]?\s*(\d{1,2}[/.-]\d{4})", head, re.I)
    date = re.search(
        r"(?:data (?:del documento|di aggiornamento))\s*[:*]*\s*(\d{1,2}[/.-]\d{1,2}[/.-]\d{4})",
        head,
        re.I,
    )
    return {
        "area": path.parts[0],
        "products": products,
        "edition": edition[1] if edition else None,
        "document_date": date[1] if date else None,
        "valid_from": None,
        "valid_to": None,
        "synthetic": True,
        "pages": len(PAGE.findall(text)),
        "metadata_status": "da_verificare",
    }


def load_sources(folder: Path, overrides_file: Path):
    if not folder.is_dir():
        raise ValueError(f"Cartella dei documenti assente: {folder}")
    overrides = json.loads(overrides_file.read_text()) if overrides_file.exists() else {}
    sources = []
    texts = {}
    for file in sorted(folder.glob("*/*.md")):
        relative = file.relative_to(folder)
        if relative.parts[0] not in AREAS:
            continue
        text = file.read_text(encoding="utf-8")
        key = relative.as_posix()
        meta = metadata(text, relative)
        override = overrides.get(key, {})
        allowed = {"products", "edition", "valid_from", "valid_to", "metadata_status", "title"}
        if extra := set(override) - allowed:
            raise ValueError(f"Metadati sconosciuti in {key}: {sorted(extra)}")
        meta.update({k: v for k, v in override.items() if k != "title"})
        source = Source(
            id="doc:" + key,
            kind=document_type(file.stem, relative.parts[0]),
            title=override.get("title", file.stem.replace("_", " ")),
            path=key,
            content_hash=digest(text),
            metadata=meta,
        )
        sources.append(source)
        texts[source.id] = text
    faq_file = folder / "faq.json"
    data = json.loads(faq_file.read_text(encoding="utf-8"))
    seen = set()
    for item in data["faq"]:
        if item["id"] in seen or not item["domanda"].strip() or not item["risposta"].strip():
            raise ValueError(f"FAQ duplicata o vuota: {item['id']}")
        seen.add(item["id"])
        source = Source(
            id="faq:" + item["id"],
            kind="faq",
            title=item["domanda"],
            path="faq.json",
            content_hash=digest(item["domanda"] + "\n" + item["risposta"]),
            metadata={
                "faq_id": item["id"],
                "categories": item.get("categorie", []),
                "products": detect_products(item["domanda"]),
                "edition": None,
                "valid_from": None,
                "valid_to": None,
                "synthetic": True,
                "original_url": item.get("url"),
                "downloaded_at": data.get("scaricato_il"),
                "duplicate_group": digest(item["domanda"].strip().casefold()),
            },
        )
        sources.append(source)
        texts[source.id] = item["risposta"].strip()
    if not sources:
        raise ValueError("Nessuna fonte trovata")
    return sources, texts
