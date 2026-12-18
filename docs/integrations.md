# Biller integrations

## Adapter boundary
Each biller implements `BillerAdapter`: `inquire`, `pay`, and `check_status`. Other modules consume
normalized result types; protocol fields, units and error codes stay inside each biller's adapter.
The registry discovers adapter packages and builds them from catalog `adapter_key`, `config`, and
`timeout_seconds`. Calls are timed and recorded in `biller_call_log`.

| Biller | Contract | Adapter behavior |
|---|---|---|
| ElectroCo | REST/JSON API v2 | HMAC-SHA256 signature, v2 field names, EGP to integer piasters |
| AquaCo | SOAP-style XML over HTTP | XML envelope, response parsing and SOAP fault mapping |
| TopUpNet | REST/JSON asynchronous | Acceptance returns pending; final result arrives at callback URL |

## Mock failure modes
- `ELECTROCO_MODE=delay` and `ELECTROCO_DELAY_SECONDS=12`: delayed response.
- `ELECTROCO_MODE=refuse`: refusal response.
- `AQUACO_MODE=refuse`: SOAP fault response.
- `TOPUPNET_RESULT=failed`: failed callback.
- `TOPUPNET_DUPLICATE_CALLBACK=true`: duplicate callback delivery.

## ElectroCo API v2 change
The v2 contract lives in `src/paylink/integrations/electroco/adapter.py` and the ElectroCo mock.
It uses `meter_id`, `reference_id`, and `amount_piasters`; all other modules continue to use EGP
`Money`. Only the adapter signs requests and converts units.

## Scope
This module owns protocol translation, transport outcomes, call logs and callback ingestion. Payment
state orchestration, holds, capture, refunds and retry scheduling belong to `payments/`.
