import asyncio
import json
from pathlib import Path

import httpx


async def main():
    ids = json.loads((Path(__file__).resolve().parents[1] / "load/items.json").read_text())
    semaphore = asyncio.Semaphore(20)
    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:8000", trust_env=False, timeout=10
    ) as client:
        for attempt in range(50):
            try:
                if (await client.get("/health/ready")).status_code == 200:
                    break
            except httpx.ConnectError:
                pass
            await asyncio.sleep(0.1)
        else:
            raise RuntimeError("API did not become ready")

        async def predict(item_id):
            async with semaphore:
                response = await client.post("/simple_predict", json={"item_id": item_id})
                if response.status_code != 200:
                    raise RuntimeError(response.text)

        await asyncio.gather(*(predict(i) for i in ids))
    print(f"Warmed {len(ids)} items")


if __name__ == "__main__":
    asyncio.run(main())
