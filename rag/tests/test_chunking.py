import re

from velaria_rag.chunking import chunk_document, chunk_faq
from velaria_rag.sources import document_type
from velaria_rag.types import Source, digest


class Tokenizer:
    revision = "test"

    def count(self, text):
        return len(re.findall(r"\w+|[^\w\s]", text))


def source(text, kind="cga"):
    return Source(
        "doc:auto/test.md",
        kind,
        "Condizioni Auto",
        "auto/test.md",
        digest(text),
        {
            "area": "auto",
            "products": ["Velaria Auto"],
            "edition": "07/2026",
        },
    )


def test_article_crosses_page_and_index_is_not_embedded():
    text = (
        "<!-- pagina 1 -->\n# Indice\nArt. 1 - Copertura 2\n"
        "<!-- pagina 2 -->\n# SEZIONE 1 — FURTO\n# Art. 1 - Copertura\n"
        "La garanzia copre il furto.\n<!-- pagina 3 -->\nSono esclusi i casi elencati.\n"
    )
    chunks, parents, omitted = chunk_document(source(text), text, Tokenizer(), 128)
    assert len(chunks) == len(parents) == 1
    assert chunks[0].metadata["article"] == "1"
    assert (chunks[0].metadata["page_start"], chunks[0].metadata["page_end"]) == (2, 3)
    assert "SEZIONE 1" in chunks[0].context
    assert "Copertura 2" not in chunks[0].text
    assert omitted


def test_large_article_keeps_parent_and_every_word():
    paragraphs = [" ".join(f"termine{i}_{j}" for j in range(70)) for i in range(8)]
    text = "<!-- pagina 1 -->\n# Art. 4.5 - Limiti\n\n" + "\n\n".join(paragraphs)
    chunks, parents, _ = chunk_document(source(text), text, Tokenizer(), 128)
    assert len(chunks) > 1
    assert len({c.parent_id for c in chunks}) == len(parents) == 1
    assert all(c.metadata["tokens"] <= 128 for c in chunks)
    for paragraph in paragraphs:
        for word in paragraph.split():
            assert any(word in c.text for c in chunks)


def test_contract_guarantee_survives_flat_topic_headings():
    text = (
        "<!-- pagina 1 -->\n# SEZIONE 4 - FURTO E INCENDIO\n"
        "# CHE COSA NON È ASSICURATO?\n# Art. 4.4 - Esclusioni\nEsclusioni della garanzia.\n"
    )
    chunks, _, _ = chunk_document(source(text), text, Tokenizer(), 128)
    assert "SEZIONE 4 - FURTO E INCENDIO" in chunks[0].context


def test_large_table_repeats_header_and_preserves_rows():
    rows = [f"| garanzia{i} | {'coperto ' * 12}|" for i in range(15)]
    text = "<!-- pagina 1 -->\n# Costi\n\n| Garanzia | Condizioni |\n| --- | --- |\n" + "\n".join(
        rows
    )
    chunks, _, _ = chunk_document(source(text, "kid"), text, Tokenizer(), 128)
    assert len(chunks) > 1
    assert all("| Garanzia | Condizioni |" in c.text for c in chunks)
    assert all(any(row in c.text for c in chunks) for row in rows)


def test_flat_dip_headings_keep_topic():
    text = (
        "<!-- pagina 1 -->\n# Che cosa è assicurato?\n# SEZIONE CASA\n"
        "# EVENTI ATMOSFERICI\nCopertura della grandine.\n"
        "# Che cosa non è assicurato?\n# EVENTI ATMOSFERICI\nEsclusione specifica.\n"
    )
    chunks, _, _ = chunk_document(source(text, "dip"), text, Tokenizer(), 128)
    assert len(chunks) == 2
    assert "Che cosa è assicurato?" in chunks[0].context
    assert "Che cosa non è assicurato?" in chunks[1].context


def test_short_form_without_headings_stays_whole():
    text = (
        "<!-- pagina 1 -->\nDati del richiedente.\n\nAllegati richiesti:\n- Documento\n- Modulo\n"
    )
    chunks, _, _ = chunk_document(source(text, "modulo"), text, Tokenizer(), 128)
    assert len(chunks) == 1
    assert "Allegati richiesti:" in chunks[0].text


def test_faq_has_two_vectors_and_one_complete_answer():
    faq = Source(
        "faq:grandine",
        "faq",
        "È coperta la grandine?",
        "faq.json",
        "hash",
        {
            "faq_id": "grandine",
            "products": [],
        },
    )
    chunk = chunk_faq(faq, "La risposta completa con esclusioni.", Tokenizer())
    assert chunk.representations[0]["text"] == faq.title
    assert "esclusioni" in chunk.representations[1]["text"]
    assert "esclusioni" in chunk.text
    assert chunk.url == "/faq/grandine"


def test_types():
    assert document_type("dip_aggiuntivo_vita", "vita_e_risparmio") == "dip_aggiuntivo"
    assert document_type("richiesta_danni_generica", "auto_e_altri_veicoli") == "modulo"
    assert document_type("regolamento_operazione_a_premio", "vita_e_risparmio") == "promozione"
