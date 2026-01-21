import uuid
import httpx
from typing import Tuple, Dict, Any

YOOKASSA_API = "https://api.yookassa.ru/v3"

class YooKassaClient:
    def __init__(self, shop_id: str, secret_key: str):
        self.auth = httpx.BasicAuth(shop_id, secret_key)

    async def create_payment(self, amount_value: str, description: str, return_url: str, metadata: Dict[str, str]) -> Tuple[str, str, Dict[str, Any]]:
        idempotence_key = uuid.uuid4().hex

        payload = {
            "amount": {"value": amount_value, "currency": "RUB"},
            "capture": True,
            "confirmation": {"type": "redirect", "return_url": return_url},
            "description": description,
            "metadata": metadata,
        }

        async with httpx.AsyncClient(timeout=30.0) as client:
            r = await client.post(
                f"{YOOKASSA_API}/payments",
                auth=self.auth,
                headers={
                    "Idempotence-Key": idempotence_key,
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            r.raise_for_status()
            data = r.json()

        return data["id"], data["confirmation"]["confirmation_url"], data

    async def get_payment(self, payment_id: str) -> Dict[str, Any]:
        async with httpx.AsyncClient(timeout=30.0) as client:
            r = await client.get(f"{YOOKASSA_API}/payments/{payment_id}", auth=self.auth)
            r.raise_for_status()
            return r.json()

    async def ping(self) -> bool:
        async with httpx.AsyncClient(timeout=30.0) as client:
            r = await client.get(f"{YOOKASSA_API}/payments?limit=1", auth=self.auth)
            return r.status_code == 200
