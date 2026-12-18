"""Mock TopUpNet REST API; accepts a top-up then calls PayLink asynchronously."""

import asyncio
import os
from uuid import uuid4

import httpx
from fastapi import FastAPI

app = FastAPI(title="Mock TopUpNet")
topups: dict[str, dict] = {}
_tasks: set[asyncio.Task[None]] = set()


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/v1/inquiries")
def inquiry(body: dict):
    return {"status": "found", "inquiry_id": f"TN-I-{body['phone_number']}", "amount_due": "50.00"}


@app.post("/v1/topups")
async def topup(body: dict):
    topup_id = f"TN-{uuid4().hex[:12]}"
    topups[body["reference"]] = {"status": "accepted", "topup_id": topup_id}
    task = asyncio.create_task(send_callback(body, topup_id))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return {"status": "accepted", "topup_id": topup_id}


async def send_callback(body: dict, topup_id: str):
    await asyncio.sleep(float(os.getenv("TOPUPNET_CALLBACK_DELAY", "2")))
    status = os.getenv("TOPUPNET_RESULT", "success")
    payload = {
        "reference": body["reference"],
        "status": status,
        "biller_reference": topup_id,
        "eventId": f"EV-{topup_id}",
    }
    callback_url = body.get("callback_url") or os.getenv(
        "PAYLINK_CALLBACK_URL", "http://app:8080/callbacks/topupnet"
    )
    for _ in range(2 if os.getenv("TOPUPNET_DUPLICATE_CALLBACK", "false").lower() == "true" else 1):
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                await client.post(callback_url, json=payload)
        except httpx.HTTPError:
            pass
    topups[body["reference"]] = {"status": status, "topup_id": topup_id}


@app.get("/v1/topups/{reference}")
def status(reference: str):
    return topups.get(reference, {"status": "pending"})
