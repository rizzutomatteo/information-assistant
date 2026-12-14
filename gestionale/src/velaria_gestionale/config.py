"""Configurazione esplicita: nessun database o segreto di default."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database: str
    jwt_secret: str
    issuer: str = "gestionale-demo"
    audience: str = "gestionale-api"
    demo_auth: bool = False
    anagrafica_database: str = ""

    def __post_init__(self):
        if not self.database:
            raise ValueError("GESTIONALE_DATABASE obbligatorio")
        if len(self.jwt_secret.encode()) < 32:
            raise ValueError("GESTIONALE_JWT_SECRET deve avere almeno 32 byte")
        if not self.issuer or not self.audience:
            raise ValueError("Issuer e audience obbligatori")

    @classmethod
    def from_env(cls):
        return cls(
            database=os.environ.get("GESTIONALE_DATABASE", ""),
            jwt_secret=os.environ.get("GESTIONALE_JWT_SECRET", ""),
            issuer=os.environ.get("GESTIONALE_JWT_ISSUER", "gestionale-demo"),
            audience=os.environ.get("GESTIONALE_JWT_AUDIENCE", "gestionale-api"),
            demo_auth=os.environ.get("GESTIONALE_DEMO_AUTH", "false").lower() == "true",
            anagrafica_database=os.environ.get("GESTIONALE_ANAGRAFICA_DATABASE", ""),
        )
