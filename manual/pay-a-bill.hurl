# Sara's payment, brief §2.2 / docs/RULES.md reference case, step by step.
# Run: hurl --test --variable host=http://localhost:8080 manual/pay-a-bill.hurl
# Needs the demo users: python scripts/dev_seed.py (see manual/README.md).
# Hurl keeps the session cookie between requests, so every step below runs as Sara.

# Step 1: login. Customers log in by phone (requirements §5 A-8).
POST {{host}}/auth/login
{
  "login": "01000000001",
  "password": "paylink"
}
HTTP 200
[Asserts]
header "Set-Cookie" contains "paylink_session="
header "Set-Cookie" contains "HttpOnly"
jsonpath "$.role" == "CUSTOMER"

# The cookie identifies Sara on every later request.
GET {{host}}/auth/me
HTTP 200
[Asserts]
jsonpath "$.name" == "Sara"
jsonpath "$.kind" == "HOLDER"

# Not built yet. Add each step here when its endpoint lands, in this order:
#   Wallet balance (FR-3):         GET  /wallet            -> available 500.00, held 0.00
#   Step 2, bill inquiry (FR-8):   ElectroCo meter 123     -> amountDue 350.00
#   Step 3, fee and total (FR-16): serviceFee 2.50, total 352.50
#   Steps 4-7, pay (FR-9):         POST /payments with an Idempotency-Key -> COMPLETED
#   Wallet after (FR-3):           available 147.50, held 0.00

# Logging out ends the session.
POST {{host}}/auth/logout
HTTP 204

GET {{host}}/auth/me
HTTP 401
[Asserts]
jsonpath "$.error.code" == "UNAUTHENTICATED"
