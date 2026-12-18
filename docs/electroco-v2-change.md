# Change Request: ElectroCo API v2

## Requirement (Brief §2.4 & §4.5)

> "ElectroCo announces a new API version: field names change, amounts move from pounds to piasters, and every request must be signed. Your architecture must absorb this by changing only the ElectroCo integration, not the rest of the system."

## Contract Summary

| Aspect | PayLink Domain (unchanged) | ElectroCo API v2 Wire Format (adapter only) |
|---|---|---|
| Base path | `BillerAdapter` (`inquire`, `pay`, `check_status`) | `/v2/bills/{meter_id}`, `/v2/payments`, `/v2/payments/{reference_id}` |
| Customer input key | `meterNumber` | `meter_id` |
| Payment reference | `PayRequest.reference` | `reference_id` |
| Money unit | `DECIMAL(12,2)` EGP (`Money`) | Integer `amount_piasters` (exact `Decimal` × 100, `ROUND_HALF_UP`) |
| Authentication | None in core modules | `X-ElectroCo-Key` + `X-ElectroCo-Signature` (`HMAC-SHA256` over `METHOD\nPATH\nBODY`) |

## Exact Files Containing ElectroCo v2

> **Transparency note on git history:** ElectroCo was implemented directly against the v2 specification in commit `02ca095` (*"feat(integrations): implement three biller adapters and local mocks (AI-assisted)"*) and hardened in `52e9c93`, rather than starting as a separate v1 commit first. Even so, the entire v2 contract is strictly confined to the ElectroCo adapter and its mock server below — zero core modules (`accounts`, `catalog`, `fees`, `fraud`, `payments`, `notifications`, `reconciliation`, `shared`) or other adapters contain any v2 logic.

| File | Why it exists |
|---|---|
| `src/paylink/integrations/electroco/adapter.py` | Translates `meterNumber` → `meter_id`, `Money` (EGP) ↔ integer `amount_piasters`, calls `/v2/*`, and signs every request with HMAC-SHA256. |
| `mocks/electroco/app.py` | Local mock server enforcing the v2 endpoints, signature header verification, and piaster amounts (plus `delay` and `refuse` failure modes). |
| `mocks/electroco/Dockerfile` | Container build for the ElectroCo mock server. |
| `docs/integrations.md` | Documents the v2 adapter boundary and mock failure modes. |
| `tests/unit/integrations/test_adapters.py` | Unit tests covering ElectroCo v2 signing, piaster conversion, and error mapping. |
| `tests/unit/integrations/test_electroco_v2_isolation.py` | Automated static check verifying that no v2 wire token (`amount_piasters`, `X-ElectroCo-Signature`, `X-ElectroCo-Key`, `/v2/bills`) appears anywhere in `src/paylink/` outside `src/paylink/integrations/electroco/`. |

## Modules Untouched by ElectroCo v2

- `src/paylink/accounts/` — **0 files changed**
- `src/paylink/catalog/` — **0 files changed**
- `src/paylink/fees/` — **0 files changed**
- `src/paylink/fraud/` — **0 files changed**
- `src/paylink/payments/` — **0 files changed**
- `src/paylink/notifications/` — **0 files changed**
- `src/paylink/reconciliation/` — **0 files changed**
- `src/paylink/shared/` — **0 files changed**
- `src/paylink/integrations/aquaco/`, `topupnet/`, `netco/`, `registry.py`, `base.py` — **0 files changed**
- `migrations/` — **0 schema changes** (all balances and payments stay `DECIMAL(12,2)` EGP per `requirements.md` §5 A-6)

## Related Modifiability Proof: Adding NetCo (HC8 / NFR-4)

For comparison, commit `2cc3b95` added a fourth biller (**NetCo**, internet, tiered fees) in only **4 new files** — zero existing files modified:

```text
 migrations/versions/0008_seed_netco.py     | 134 +++++++++++++++++++++++++++++
 src/paylink/integrations/netco/__init__.py |   1 +
 src/paylink/integrations/netco/adapter.py  | 124 ++++++++++++++++++++++++++
 tests/hard/hc8_add_biller.py               |  73 ++++++++++++++++
 4 files changed, 332 insertions(+)
```
