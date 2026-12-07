import httpx
import pytest

from velaria_rag.api import create_app
from velaria_rag.config import Settings


class FakeDatabase:
    def initialize(self):
        pass

    def active(self):
        return {"id": "test-build", "manifest": {"counts": {"faq": 1}}}


class FakeRetriever:
    database = FakeDatabase()

    def close(self):
        pass

    def search(self, *args):
        return {
            "build_id": "test-build",
            "hits": [
                {
                    "id": "a",
                    "text": "Il modulo richiede la firma.",
                    "context": "Moduli",
                    "similarity": 0.9,
                    "citation": "[Modulo](/documenti/auto/modulo#pagina-1)",
                }
            ],
        }


@pytest.mark.asyncio
async def test_turn_contract_and_source_links():
    app = create_app(Settings(), FakeRetriever())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        response = await client.post("/turno", json={"messaggio": "Come compilo il modulo?"})
        assert response.status_code == 200
        assert "event: stato" in response.text
        assert "event: risposta" in response.text
        assert "Il modulo richiede la firma." in response.text
        assert "/documenti/auto/modulo#pagina-1" in response.text
        bad = await client.post("/turno", json={"messaggio": ""})
        assert bad.status_code == 422


@pytest.mark.asyncio
async def test_public_baseline_does_not_claim_access_to_policies():
    app = create_app(Settings(), FakeRetriever())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/turno",
            json={"messaggio": "Mostra le mie polizze"},
            headers={"Authorization": "Bearer untrusted"},
        )
        assert '"intento": "dati_personali"' in response.text
        assert "non è ancora collegato" in response.text
