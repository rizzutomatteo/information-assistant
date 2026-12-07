from dataclasses import asdict, dataclass, field
from hashlib import sha256


def digest(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


@dataclass
class Source:
    id: str
    kind: str
    title: str
    path: str
    content_hash: str
    metadata: dict = field(default_factory=dict)


@dataclass
class Passage:
    id: str
    source_id: str
    parent_id: str
    kind: str
    text: str
    context: str
    url: str
    metadata: dict
    representations: list[dict] = field(default_factory=list)

    def record(self):
        return asdict(self)
