"""Mock ElectroCo v2: signed REST/JSON, amounts in integer piasters."""

import asyncio
import hashlib
import hmac
import os

from fastapi import FastAPI, Header, HTTPException, Request

app = FastAPI(title="Mock ElectroCo v2")
SECRET = os.getenv("ELECTROCO_SIGNING_SECRET", "local-electroco-secret")
payments: dict[str, dict] = {}


async def verify(request: Request, x_electroco_signature: str = Header()):
    body = await request.body()
    canonical = b"\n".join((request.method.encode(), request.url.path.encode(), body))
    expected = hmac.new(SECRET.encode(), canonical, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, x_electroco_signature):
        raise HTTPException(401, "invalid signature")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/v2/bills/{meter_id}")
async def inquiry(meter_id: str, request: Request, x_electroco_signature: str = Header()):
    await verify(request, x_electroco_signature)
    if meter_id in {"missing", "000"}:
        return {"status": "not_found", "error_code": "METER_NOT_FOUND"}
    return {"status": "found", "bill_reference": f"EC-{meter_id}", "amount_piasters": 35000}


@app.post("/v2/payments")
async def pay(request: Request, x_electroco_signature: str = Header()):
    await verify(request, x_electroco_signature)
    body = await request.json()
    if os.getenv("ELECTROCO_MODE") == "delay":
        await asyncio.sleep(float(os.getenv("ELECTROCO_DELAY_SECONDS", "12")))
    if os.getenv("ELECTROCO_MODE") == "refuse":
        return {
            "status": "failed",
            "error_code": "BILL_ALREADY_PAID",
            "message": "Bill already paid.",
        }
    reference = body["reference_id"]
    payments[reference] = {"status": "paid", "transaction_id": f"EC-TX-{reference}"}
    return payments[reference]


@app.get("/v2/payments/{reference}")
async def status(reference: str, request: Request, x_electroco_signature: str = Header()):
    await verify(request, x_electroco_signature)
    return payments.get(reference, {"status": "pending"})
