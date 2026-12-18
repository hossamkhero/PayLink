# Design Pattern Catalogue

PayLink applies **six** design patterns (five required by brief §3.4 & §4.3, plus Observer/Event Bus introduced during the Phase 2 architecture evolution). Every pattern solves a concrete requirement from the brief.

## Pattern-to-Folder Map

| # | Pattern | Category | Repository Location | Requirement / Hard Case |
|---|---|---|---|---|
| 1 | **Adapter** | Structural | `src/paylink/integrations/base.py`, `electroco/`, `aquaco/`, `topupnet/`, `netco/` | FR-15, ElectroCo v2, NFR-4, HC8 |
| 2 | **Factory (Self-Registering)** | Creational | `src/paylink/integrations/registry.py` | FR-15, NFR-4, HC8 |
| 3 | **State (Transition Table)** | Behavioral | `src/paylink/payments/states.py` | FR-11, brief §2.5 |
| 4 | **Strategy** | Behavioral | `src/paylink/fees/service.py` | FR-16, BR-3–BR-6 |
| 5 | **Chain of Responsibility** | Behavioral | `src/paylink/fraud/service.py` | FR-18, FR-19, BR-1, BR-2, BR-8 |
| 6 | **Observer / Event Bus** *(extra)* | Behavioral | `src/paylink/shared/events.py`, `notifications/worker.py`, `reconciliation/worker.py` | Phase 2 evolution, FR-22, FR-26, HC5 |

---

## 1. Adapter (`integrations/`)

**Problem:** Each biller speaks a different protocol, field schema, unit, and error model: ElectroCo uses REST/JSON v2 with HMAC-SHA256 signing and integer piasters; AquaCo uses SOAP-style XML; TopUpNet is asynchronous REST with callbacks; NetCo uses its own REST invoice/receipt schema. Calling billers directly from `payments/service.py` would scatter protocol logic and break `payments` whenever ElectroCo changes its API.

**Code before (illustrative naive branching):**
```python
def call_biller(biller_code: str, amount_egp: Decimal, fields: dict[str, str]):
    if biller_code == "ELECTROCO":
        payload = {"meter_id": fields["meterNumber"], "amount_piasters": int(amount_egp * 100)}
        return httpx.post("http://electroco:8001/v2/payments", json=payload).json()
    elif biller_code == "AQUACO":
        xml = f"<soap:Envelope>...<account>{fields['accountNumber']}</account>...</soap:Envelope>"
        return httpx.post("http://aquaco:8002/soap", content=xml).text
    # Every new biller or API v2 change edits payments/!
```

**AI refactoring prompt & answer:**
- *Prompt:* "Refactor biller HTTP calls behind a `BillerAdapter` ABC with `inquire`, `pay`, and `check_status`. Return a sealed set of dataclasses (`BillerAccepted`, `BillerRefused`, `BillerTimedOut`, `BillerPending`, `BillerError`) so callers never see raw HTTP/XML/JSON or piasters."
- *Answer:* Proposed `BillerAdapter(ABC)` plus frozen `BillerResult` dataclasses and per-biller adapter classes. In the first draft, it also put `httpx` inside `[dependency-groups].dev` instead of runtime dependencies, returned raw `dict` on inquiry, and converted piasters with `float(amount) * 100`.

**Critique of AI answer:**
- **Risky:** `float(amount) * 100` violates BR-12 ("all money uses exact decimal types, never floating point") and can lose a piaster on binary rounding (e.g., `19.99 * 100`).
- **Wrong:** Putting `httpx` in dev dependencies breaks the production Docker image (`uv sync --no-dev`); fixed in `52e9c93`.
- **Unnecessary:** Returning raw `dict` leaks biller-specific field names back into `payments`. Replaced with typed `BillerAccepted(amount_due=...)` / `BillerRefused(reason=...)`.

**Final code (`src/paylink/integrations/base.py` & `electroco/adapter.py`):**
```python
@dataclass(frozen=True, kw_only=True)
class PayRequest:
    reference: str
    amount: Money  # always DECIMAL(12,2) EGP
    input_fields: dict[str, str]
    callback_url: str | None = None


@dataclass(frozen=True, kw_only=True)
class BillerAccepted(BillerResult):
    amount_due: Money | None = None
```
Each adapter translates `PayRequest` → wire format and wire response → `BillerResult`.

---

## 2. Factory — Self-Registering Registry (`integrations/registry.py`)

**Problem:** Even with adapters, `payments` still needs to instantiate the right adapter from a catalog row's `adapter_key`. A central `if/elif` factory inside `registry.py` or `payments/service.py` still forces editing an existing file whenever a new biller (NetCo) is added, violating NFR-4 / HC8.

**Code before (central switch):**
```python
def build_adapter(key: str, config: dict, timeout: int) -> BillerAdapter:
    if key == "electroco":
        return ElectroCoAdapter(config, timeout)
    if key == "aquaco":
        return AquaCoAdapter(config, timeout)
    if key == "topupnet":
        return TopUpNetAdapter(config, timeout)
    raise ValueError(key)
```

**AI refactoring prompt & answer:**
- *Prompt:* "Replace the `if/elif` adapter factory with a self-registering decorator `@register(key)` and automatic package discovery using `pkgutil.iter_modules` so adding `integrations/<new>/adapter.py` requires zero edits to existing files."
- *Answer:* Generated an `ADAPTERS` dict, `@register(key)` decorator, and `load_adapters()` scanning `paylink.integrations.__path__`. The initial snippet silently overwrote duplicate keys and did not call `load_adapters()` automatically from `build_adapter()`.

**Critique of AI answer:**
- **Risky:** Silently overwriting `ADAPTERS[key]` hides accidental key collisions between two biller folders. Added an explicit `ValueError` guard when two different classes claim the same key.
- **Wrong:** Requiring callers to remember `load_adapters()` before `build_adapter()` breaks isolated unit tests that import only `registry`. Called `load_adapters()` inside `build_adapter()`.

**Final code (`src/paylink/integrations/registry.py`):**
```python
def register(key: str) -> Callable[[type[BillerAdapter]], type[BillerAdapter]]:
    def add(adapter: type[BillerAdapter]) -> type[BillerAdapter]:
        if key in ADAPTERS and ADAPTERS[key] is not adapter:
            raise ValueError(f"two adapters registered as {key!r}")
        ADAPTERS[key] = adapter
        return adapter

    return add


def load_adapters() -> None:
    for folder in pkgutil.iter_modules(paylink.integrations.__path__):
        if folder.ispkg:
            importlib.import_module(f"paylink.integrations.{folder.name}.adapter")
```

---

## 3. State — Explicit Transition Table (`payments/states.py`)

**Problem:** A payment can move through 8 states (`INITIATED`, `FUNDS_HELD`, `SENT_TO_BILLER`, `COMPLETED`, `FAILED`, `UNKNOWN`, `REJECTED`, `REFUNDED`), and only the 9 transitions in brief §2.5 are legal. `COMPLETED`, `REJECTED`, and `REFUNDED` are final; `UNKNOWN` must never jump straight to `REFUNDED`. Setting `payment.status = "..."` directly risks illegal transitions (e.g., refunding an already completed or unknown payment).

**Code before (scattered assignments):**
```python
payment.status = "REFUNDED"  # No check that it was FAILED or that hold was released!
```

**AI refactoring prompt & answer:**
- *Prompt:* "Implement the payment state machine from brief §2.5 using Python 3.12 `StrEnum` for `PaymentStatus` and `PaymentEvent`. Reject any illegal transition with a 422 `IllegalTransition` error."
- *Answer:* Generated 8 full `PaymentState` subclasses (GoF class-per-state, ~180 lines of boilerplate) with one method per event.

**Critique of AI answer:**
- **Unnecessary:** In PayLink, transitions carry no per-state instance fields; 8 separate classes obscure the exact 9-row table in brief §2.5 and make it harder to cross-check against the seeded `payment_transition_rule` DB table.
- **Fixed:** Replaced the 8 classes with an immutable `TRANSITIONS` dictionary mapping `(PaymentStatus, PaymentEvent) -> PaymentStatus` plus a single `next_status()` gatekeeper. The entire legal life cycle is readable in 20 lines and mirrored 1-to-1 by a unit test against `payment_transition_rule`.

**Final code (`src/paylink/payments/states.py`):**
```python
TRANSITIONS: Mapping[PaymentStatus, Mapping[PaymentEvent, PaymentStatus]] = {
    PaymentStatus.INITIATED: {
        PaymentEvent.FUNDS_HELD: PaymentStatus.FUNDS_HELD,
        PaymentEvent.REJECTED: PaymentStatus.REJECTED,
    },
    PaymentStatus.FUNDS_HELD: {PaymentEvent.SENT_TO_BILLER: PaymentStatus.SENT_TO_BILLER},
    PaymentStatus.SENT_TO_BILLER: {
        PaymentEvent.CONFIRMED: PaymentStatus.COMPLETED,
        PaymentEvent.REFUSED: PaymentStatus.FAILED,
        PaymentEvent.TIMED_OUT: PaymentStatus.UNKNOWN,
    },
    PaymentStatus.UNKNOWN: {
        PaymentEvent.CONFIRMED: PaymentStatus.COMPLETED,
        PaymentEvent.REFUSED: PaymentStatus.FAILED,
    },
    PaymentStatus.FAILED: {PaymentEvent.HOLD_RELEASED: PaymentStatus.REFUNDED},
}
```

---

## 4. Strategy (`fees/service.py`)

**Problem:** Services are priced using three distinct models — fixed (`2.50 EGP`), percentage with minimum (`1.5%`, min `1 EGP`), and tiered bands (`2 EGP` ≤ `200`, `4 EGP` above) — plus optional time-bounded promotions (BR-3–BR-6). Hardcoding an `if/elif` tree inside `quote()` makes adding a new pricing model harder and couples rule dispatch to promotion/snapshot logic.

**Code before (inline conditionals):**
```python
def quote(service, amount):
    if service.category in ("ELECTRICITY", "WATER"):
        return Decimal("2.50")
    elif service.category == "MOBILE":
        return max(Decimal("1.00"), amount * Decimal("0.015"))
    elif service.category == "INTERNET":
        return Decimal("2.00") if amount <= 200 else Decimal("4.00")
```

**AI refactoring prompt & answer:**
- *Prompt:* "Implement fee calculation as a Strategy pattern reading `FeeRule`, `FeeTier`, and `Promotion` from Postgres. Return a frozen `FeeQuote` containing a JSON snapshot."
- *Answer:* Generated callable strategy functions (`fixed_fee`, `percentage_fee`, `tiered_fee`) in a `CALCULATORS` dispatch table. Two bugs slipped into the initial logic: (1) a missing `fixed_amount`/`percentage` crashed with `TypeError` (500), and (2) an active promotion unconditionally overwrote the rule's fee even when `fee_override` was *higher* than the normal fee.

**Critique of AI answer:**
- **Wrong (bug 1):** Incomplete admin-entered rules must fail with a clear `422 FEE_RULE_INCOMPLETE`, not a 500 crash (fixed in `3ac0023`).
- **Wrong (bug 2):** A promotion must never charge the customer *more* than the standard fee; added `if promotion.fee_override >= from_rule.fee: promotion = None` (fixed in `275ff1a`).

**Final code (`src/paylink/fees/service.py`):**
```python
CALCULATORS: dict[str, Callable[[Session, FeeRule, Money], RuleFee]] = {
    "FIXED": fixed_fee,
    "PERCENTAGE": percentage_fee,
    "TIERED": tiered_fee,
}
```
`quote()` looks up `CALCULATORS[rule.fee_type]`, applies the cheapest beneficial promotion, and freezes the immutable `FeeQuote.snapshot`.

---

## 5. Chain of Responsibility (`fraud/service.py`)

**Problem:** Every submitted payment must pass five independent checks in a strict product order: (1) manual/active block, (2) velocity (> 5 payments in 60 s → 10-min block), (3) single-payment limit, (4) minimum amount (`5 EGP`), and (5) daily limit (`5,000` basic / `30,000` verified, Cairo timezone). The first failing rule wins and returns a clear rejection reason code.

**Code before (monolithic validator):**
```python
def validate_payment(db, payment):
    # One 120-line function mixing block queries, velocity inserts, and limit math
    ...
```

**AI refactoring prompt & answer:**
- *Prompt:* "Refactor fraud validation into an ordered Chain of Responsibility where each rule has signature `(Session, Payment) -> str | None` and the first non-None reason rejects the payment. Include row-level locking to prevent concurrent daily-limit bypasses."
- *Answer:* Built `RULES = (blocked, velocity, single_limit, minimum_amount, daily_limit)` and `check()`. Early drafts used `SELECT ... FOR UPDATE` after inserting the payment row, and omitted the `ADMIN` audit row when the velocity rule inserted an `AccountBlock`.

**Critique of AI answer:**
- **Risky (deadlock):** Inserting `Payment` first acquires a `FOR KEY SHARE` lock on `account_holder` via its FK; upgrading to `FOR UPDATE` inside two concurrent transactions deadlocks. Fixed by calling `lock_account()` **before** inserting `Payment` and using `with_for_update(key_share=True)` (`FOR NO KEY UPDATE`).
- **Wrong (missing audit):** Auto-blocking an account on velocity is a security-relevant state change that requires an `ADMIN` audit row (`BLOCK_ACCOUNT` / `VELOCITY`, actor `SYSTEM`); fixed in `1764360`.

**Final code (`src/paylink/fraud/service.py`):**
```python
Rule = Callable[[Session, Payment], str | None]


def check(db: Session, payment: Payment) -> str | None:
    lock_account(db, payment.account_holder_id)
    for rule in RULES:
        reason = rule(db, payment)
        if reason is not None:
            return reason
    return None


RULES: tuple[Rule, ...] = (blocked, velocity, single_limit, minimum_amount, daily_limit)
```

---

## 6. Observer / Event Bus (`shared/events.py`) — *Phase 2 Evolution*

**Problem:** Calling `notifications.queue_payment_result()` directly inside `payments/service.py` tightly coupled payment completion/refund to the notifications module, and kept reconciliation synchronous.

**Code before:**
```python
# src/paylink/payments/service.py
from paylink.notifications import service as notifications

...
notifications.queue_payment_result(db, payment, "COMPLETED")
```

**AI refactoring prompt & answer:**
- *Prompt:* "Decouple `payments` from `notifications` and support async `reconciliation` using an `EventBus` backed by Redis Streams when `PAYLINK_REDIS_URL` is configured, and an in-memory synchronous bus in tests."
- *Answer:* Proposed `DomainEvent`, `subscribe()`, `InMemoryEventBus`, and `RedisEventBus` calling `client.xadd(...)` directly inside `publish()`.

**Critique of AI answer:**
- **Risky (phantom events):** Calling `xadd()` inside `publish()` before `session.commit()` lets `notification-worker` consume `payment.completed` for a transaction that later rolls back (or before the committed row is visible). Fixed by buffering events in `db.info` and flushing them inside SQLAlchemy's `after_commit` hook (dropping them on `after_rollback`).
- **Risky (duplicates):** Redis Streams consumer groups deliver at-least-once. Made `notifications.queue_payment_result` idempotent per `(payment_id, channel)` and `reconciliation.handle_reconciliation_requested` skip already-`COMPLETED` runs.

**Final code (`src/paylink/payments/service.py` & `shared/events.py`):**
```python
events.publish(
    db,
    events.PAYMENT_COMPLETED,
    {"payment_id": str(payment.id), "reference": payment.reference},
)
```
