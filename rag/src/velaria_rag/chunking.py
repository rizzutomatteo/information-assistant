"""Confini deterministici per tipo; pagine e righe restano riferimenti alla fonte."""

import re
from dataclasses import dataclass

from .sources import PAGE
from .types import Passage, Source, digest

VERSION = "struttura-v1"
HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
ARTICLE = re.compile(r"^(?:#{1,6}\s*)?(?:\*\*)?(Art(?:icolo)?\.?\s*(\d+(?:\.\d+)*).*)", re.I)
SECTION = re.compile(r"^(?:SEZIONE\s+\d+|[A-Z]\.\s|NORME COMUNI|DEFINIZIONI)", re.I)
TOPIC = re.compile(
    r"^(?:Che (?:cosa|tipo)|Ci sono|Dove |Quando |Come |A chi |Quali |Per quanto)", re.I
)
COMMENT = re.compile(r"<!--.*?-->", re.S)
DEFINITION = re.compile(r"^\*\*([^*]{2,100})\*\*\s*[:–-]\s*\S")
NUMBERED = re.compile(r"^(\d{1,2}[.)]\s+[A-ZÀ-Ü][^.!?]{2,90})$")


class QwenTokenizer:
    def __init__(self, model: str, revision: str):
        from huggingface_hub import hf_hub_download
        from tokenizers import Tokenizer

        file = hf_hub_download(model, "tokenizer.json", revision=revision, token=False)
        self.revision = file.split("/snapshots/")[-1].split("/")[0]
        self.tokenizer = Tokenizer.from_file(file)
        self.tokenizer.no_truncation()
        self.tokenizer.no_padding()

    def count(self, text: str) -> int:
        return len(self.tokenizer.encode(text, add_special_tokens=False).ids)


@dataclass
class Line:
    text: str
    number: int
    page: int | None


@dataclass
class Section:
    title: str
    path: list[str]
    article: str | None
    lines: list[Line]


def sections(source: Source, text: str):
    result = []
    excluded = []
    current = []
    path = []
    title, article, page = source.title, None, None
    toc = False
    topic, guarantee = "", ""
    contract_section = ""
    glossary = False

    def flush():
        nonlocal current
        if any(line.text.strip() and not HEADING.match(line.text) for line in current):
            titles = [v for _, v in path]
            if source.kind == "cga" and contract_section and contract_section not in titles:
                titles.insert(0, contract_section)
            result.append(Section(title, titles, article, current))
        current = []

    # Un commento può occupare più righe; sostituirlo con altrettante righe preserva i numeri.
    def remove_comment(match):
        return match[0] if PAGE.fullmatch(match[0]) else "\n" * match[0].count("\n")

    cleaned = COMMENT.sub(remove_comment, text)
    for number, raw in enumerate(cleaned.splitlines(), 1):
        if marker := PAGE.search(raw):
            page = int(marker[1])
            continue
        heading = HEADING.match(raw)
        value = heading[2].strip("* ") if heading else raw.strip().strip("* ")
        art = ARTICLE.match(raw.strip())
        if heading and value.casefold() in {"indice", "sommario"}:
            flush()
            toc = True
        elif toc and heading and not art and not re.search(r"\s\d+\s*$", value):
            toc = False
        if toc:
            if raw.strip():
                excluded.append({"line": number, "reason": "indice"})
            continue
        definition = DEFINITION.match(raw) if glossary else None
        numbered = NUMBERED.match(raw.strip()) if source.kind in {"privacy", "promozione"} else None
        structural = source.kind == "cga" and len(value) < 180 and SECTION.match(value)
        if heading or art or definition or numbered or structural:
            flush()
            title = art[1].strip("* ") if art else value
            article = art[2] if art else None
            if definition:
                title = definition[1]
            if source.kind == "cga" and SECTION.match(title):
                contract_section = title
            if not art and not definition:
                glossary = "definizion" in title.casefold()
            if source.kind in {"dip", "dip_aggiuntivo"}:
                if TOPIC.match(title):
                    topic, guarantee = title, ""
                elif SECTION.match(title):
                    guarantee = title
                titles = list(dict.fromkeys(v for v in (topic, guarantee, title) if v))
                path = list(enumerate(titles, 1))
            elif art:
                # L'articolo è figlio della sezione, anche quando nel Markdown ha livello #.
                path = [(d, v) for d, v in path if not ARTICLE.match(v)]
                path.append((7, title))
            elif definition:
                path = [(1, "Definizioni"), (2, title)]
            else:
                level = len(heading[1]) if heading else 2
                path = [(d, v) for d, v in path if d < level]
                path.append((level, title))
            current.append(Line(raw, number, page))
        else:
            current.append(Line(raw, number, page))
    flush()
    return result, excluded


def paragraphs(lines: list[Line]):
    groups, current = [], []
    for line in lines:
        if not line.text.strip():
            if current:
                groups.append(current)
                current = []
        else:
            current.append(line)
    if current:
        groups.append(current)
    # Un'introduzione che termina con ':' rimane con l'elenco o la tabella successivi.
    merged = []
    for group in groups:
        if merged and merged[-1][-1].text.rstrip().endswith(":"):
            merged[-1].extend(group)
        elif merged and re.match(r"^(?:\(\d+\)|\[\d+\]|Nota\b|AVVERTENZA)", group[0].text):
            merged[-1].extend(group)
        else:
            merged.append(group)
    return merged


def split_large(lines: list[Line], tokenizer, budget: int):
    """Tabelle per righe con intestazioni, prosa per frasi, poi per parole se necessario."""
    rows = [i for i, line in enumerate(lines) if line.text.lstrip().startswith("|")]
    separator = next((i for i in rows if re.match(r"^\s*\|?[\s:|\-]+\|\s*$", lines[i].text)), None)
    if separator is not None and len(rows) > 2:
        prefix = lines[: separator + 1]
        suffix = lines[rows[-1] + 1 :]
        if tokenizer.count("\n".join(line.text for line in [*prefix, *suffix])) < budget:
            group = list(prefix)
            for line in lines[separator + 1 : rows[-1] + 1]:
                if (
                    len(group) > len(prefix)
                    and tokenizer.count("\n".join(x.text for x in [*group, line, *suffix])) > budget
                ):
                    yield [*group, *suffix]
                    group = list(prefix)
                group.append(line)
            if len(group) > len(prefix):
                yield [*group, *suffix]
            return
    units = []
    for line in lines:
        for sentence in re.split(r"(?<=[.!?;])\s+(?=[A-ZÀ-Ü\d])", line.text):
            if tokenizer.count(sentence) <= budget:
                units.append(Line(sentence, line.number, line.page))
                continue
            words, part = sentence.split(), []
            for word in words:
                if tokenizer.count(" ".join([*part, word])) > budget:
                    if not part:
                        raise ValueError(f"Token indivisibile oltre budget: riga {line.number}")
                    units.append(Line(" ".join(part), line.number, line.page))
                    part = []
                part.append(word)
            if part:
                units.append(Line(" ".join(part), line.number, line.page))
    current = []
    for line in units:
        if current and tokenizer.count("\n".join(x.text for x in [*current, line])) > budget:
            yield current
            current = []
        current.append(line)
    if current:
        yield current


def chunk_document(source: Source, text: str, tokenizer, max_tokens: int):
    parents, passages = [], []
    logical, excluded = sections(source, text)
    for section in logical:
        context = "\n".join(
            dict.fromkeys(
                [
                    source.title,
                    *source.metadata.get("products", []),
                    *(
                        [f"Edizione {source.metadata['edition']}"]
                        if source.metadata.get("edition")
                        else []
                    ),
                    *section.path,
                ]
            )
        )
        budget = max_tokens - tokenizer.count(context + "\n\n") - 8
        if budget < 64:
            raise ValueError(f"Contesto troppo lungo: {source.path}, {section.title}")
        parent_id = digest(f"{source.id}:{source.content_hash}:{section.lines[0].number}")
        parents.append(
            {
                "id": parent_id,
                "source_id": source.id,
                "title": section.title,
                "text": "\n".join(x.text for x in section.lines).strip(),
                "section_path": section.path,
                "article": section.article,
                "line_start": section.lines[0].number,
                "line_end": section.lines[-1].number,
            }
        )
        atoms = []
        for group in paragraphs(section.lines):
            if all(HEADING.match(line.text) for line in group):
                continue
            if tokenizer.count("\n".join(x.text for x in group)) > budget:
                atoms.extend(split_large(group, tokenizer, budget))
            else:
                atoms.append(group)
        groups, current = [], []
        for group in atoms:
            trial = "\n\n".join("\n".join(x.text for x in g) for g in [*current, group])
            if current and tokenizer.count(trial) > budget:
                groups.append([line for atom in current for line in atom])
                current = []
            current.append(group)
        if current:
            groups.append([line for atom in current for line in atom])
        for index, group in enumerate(groups):
            body = "\n".join(line.text for line in group).strip()
            if not body:
                continue
            contextualized = context + "\n\n" + body
            count = tokenizer.count(contextualized)
            # Una riga tabellare resta integra, con un tetto dedicato comunque sotto il
            # contesto di Ollama (4096). L'eccezione è esplicita nel rapporto di qualità.
            table_overflow = any(line.text.lstrip().startswith("|") for line in group)
            if count > max_tokens and (not table_overflow or count > 3072):
                raise ValueError(f"Chunk oltre budget: {source.path}:{group[0].number}")
            pages = [line.page for line in group if line.page is not None]
            meta = {
                **source.metadata,
                "section_path": section.path,
                "article": section.article,
                "page_start": min(pages) if pages else None,
                "page_end": max(pages) if pages else None,
                "line_start": min(line.number for line in group),
                "line_end": max(line.number for line in group),
                "tokens": count,
                "part": index + 1,
                "parts": len(groups),
                "table_overflow": count > max_tokens,
            }
            url = "/documenti/" + source.path.removesuffix(".md")
            if pages:
                url += f"#pagina-{min(pages)}"
            passages.append(
                Passage(
                    id=digest(f"{VERSION}:{max_tokens}:{parent_id}:{index}:{contextualized}"),
                    source_id=source.id,
                    parent_id=parent_id,
                    kind=source.kind,
                    text=body,
                    context=context,
                    url=url,
                    metadata=meta,
                    representations=[{"kind": "document", "text": contextualized}],
                )
            )
    return passages, parents, excluded


def chunk_faq(source: Source, answer: str, tokenizer):
    question = source.title
    context = "\n".join(source.metadata.get("products", []))
    complete = f"{question}\n\n{answer}"
    return Passage(
        id=digest(f"{VERSION}:{source.id}:{source.content_hash}"),
        source_id=source.id,
        parent_id=source.id,
        kind="faq",
        text=complete,
        context=f"{context}\n{question}".strip(),
        url="/faq/" + source.metadata["faq_id"],
        metadata={**source.metadata, "tokens": tokenizer.count(complete)},
        representations=[
            {"kind": "question", "text": f"{context}\n{question}".strip()},
            {"kind": "question_answer", "text": f"{context}\n{complete}".strip()},
        ],
    )
