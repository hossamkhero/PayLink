# Style

How the code looks, beyond what `ruff format` decides. Ruff sets line breaks, quotes and commas, and
keeps blank lines you write inside a function, but it never adds one. These rules say where they go.

## Blank lines between statements

Code reads in paragraphs: a few lines that do one thing, then a blank line. Between two statements in the
same block:

| Between | Blank line |
|---|---|
| A block (`if`, `for`, `while`, `with`, `try`, `match`, a nested `def` or `class`) and anything else | always |
| A statement over several lines and anything else | always (it reads as a block) |
| Two one-line statements of the same kind | may touch |
| One-line statements of different kinds | always |
| Before `return`, `raise`, `break` or `continue` | always, unless it's first in its block |
| The first or last statement in a block | never forced |

The kinds are: assignments (`a = b`, `a: int = b`, `a += 1`), calls (including `await` and `yield`),
imports, `assert`s, and `del`. Imports stay together even when their names wrap onto several lines.

A comment above a statement belongs to it, so the blank line goes above the comment.

```python
def hold(wallet: Wallet, amount: Money, payment_id: UUID) -> LedgerEntry:
    balance = wallet.balance()

    if balance.available < amount:
        raise InsufficientFunds(wallet.id, amount)

    entry = LedgerEntry.hold(wallet.id, amount, payment_id)
    audit = AuditRecord.for_money(entry)

    # Both rows land in the same transaction, or neither does.
    session.add(entry)
    session.add(audit)

    return entry
```

## A comment above every condition that needs decoding

Put a line above an `if` that says what its condition means, in plain words: what the values are and
what the test is asking about them. Not what the body does, and not why the code exists. A reader should
understand the condition without decoding the expression.

Any condition with `and` or `or` gets one, and so does any other condition you have to stop and work
out. A plain `if not query:` doesn't. One comment above an `if … elif` chain covers all its branches.

```python
# Moving to Refunded needs a Failed payment and a hold-released event; anything else is illegal.
if payment.status is not PaymentStatus.FAILED or event is not PaymentEvent.HOLD_RELEASED:
    raise IllegalTransition(payment.status, event)
```

## The check

`ruff check` and `ruff format --check` run in CI. No tool checks the two rules above; they're on whoever
writes the code and whoever reviews the pull request.
