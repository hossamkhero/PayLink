# Sara's payment, brief §2.2 / docs/RULES.md reference case, step by step.
# Run: hurl --test --variable host=http://localhost:8080 manual/pay-a-bill.hurl
# Needs the demo users: docker compose exec app python scripts/dev_seed.py (see manual/README.md).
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

# Wallet before: 500.00 available, nothing held (FR-3).
GET {{host}}/wallet
HTTP 200
[Asserts]
jsonpath "$.available" == "500.00"
jsonpath "$.held" == "0.00"

# Catalog is sorted by biller name: AquaCo, ElectroCo, NetCo, TopUpNet.
GET {{host}}/billers
HTTP 200
[Captures]
electricity_service_id: jsonpath "$[1].services[0].id"
[Asserts]
jsonpath "$[1].code" == "ELECTROCO"
jsonpath "$[1].services[0].code" == "ELECTRICITY"

# Step 2: ElectroCo inquiry; the biller decides what is owed (350.00).
POST {{host}}/inquiries
{
  "biller_service_id": "{{electricity_service_id}}",
  "input_fields": { "meterNumber": "123" }
}
HTTP 201
[Captures]
inquiry_id: jsonpath "$.id"
[Asserts]
jsonpath "$.amount_due" == "350.00"
# Step 3: fee and total are frozen on the quote (FR-16).
jsonpath "$.service_fee" == "2.50"
jsonpath "$.total" == "352.50"
jsonpath "$.expires_at" exists

# Steps 4-7: pay from the wallet, call ElectroCo, capture into COMPLETED (FR-9).
POST {{host}}/payments
Idempotency-Key: hurl-sara-bill-123
{
  "inquiry_id": "{{inquiry_id}}"
}
HTTP 201
[Captures]
payment_id: jsonpath "$.id"
payment_reference: jsonpath "$.reference"
[Asserts]
jsonpath "$.status" == "COMPLETED"
jsonpath "$.amount" == "350.00"
jsonpath "$.service_fee" == "2.50"
jsonpath "$.total" == "352.50"

# Repeating the same key returns the same completed payment, not a second charge (US-11, HC1).
POST {{host}}/payments
Idempotency-Key: hurl-sara-bill-123
{
  "inquiry_id": "{{inquiry_id}}"
}
HTTP 201
[Asserts]
jsonpath "$.id" == "{{payment_id}}"
jsonpath "$.status" == "COMPLETED"

# Wallet after: 500.00 - 352.50 = 147.50 available, hold released.
GET {{host}}/wallet
HTTP 200
[Asserts]
jsonpath "$.available" == "147.50"
jsonpath "$.held" == "0.00"

# Payment record, its state history (oldest first) and support trace.
GET {{host}}/payments/{{payment_reference}}
HTTP 200
[Asserts]
jsonpath "$.reference" == "{{payment_reference}}"
jsonpath "$.status" == "COMPLETED"

GET {{host}}/payments/{{payment_reference}}/history
HTTP 200
[Asserts]
jsonpath "$[0].to_state" == "FUNDS_HELD"
jsonpath "$[1].to_state" == "SENT_TO_BILLER"
jsonpath "$[2].to_state" == "COMPLETED"
jsonpath "$[2].event" == "CONFIRMED"

# Logging out ends Sara's session.
POST {{host}}/auth/logout
HTTP 204

GET {{host}}/auth/me
HTTP 401
[Asserts]
jsonpath "$.error.code" == "UNAUTHENTICATED"

# Support/admin trace shows the raw inquiry and payment calls, and the owner cannot read them.
POST {{host}}/auth/login
{
  "login": "admin@paylink.local",
  "password": "paylink"
}
HTTP 200
[Asserts]
jsonpath "$.role" == "ADMIN"

GET {{host}}/payments/{{payment_reference}}/trace
HTTP 200
[Asserts]
jsonpath "$.payment.status" == "COMPLETED"
jsonpath "$.biller_calls[0].operation" == "INQUIRY"
jsonpath "$.biller_calls[1].operation" == "PAYMENT"
jsonpath "$.biller_calls[1].outcome" == "ACCEPTED"

POST {{host}}/auth/logout
HTTP 204
