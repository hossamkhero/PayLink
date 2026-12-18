# Manual testing

Two ways to poke the running app by hand. Both keep the login cookie for you.

## Setup

```bash
docker compose up -d                                 # app on :8080, migrations run on start
docker compose exec app python scripts/dev_seed.py   # demo users, safe to run twice
```

Demo users, all with the password `paylink`:

| Who | Login | Role |
|---|---|---|
| Sara | `01000000001` | Customer, basic, 500.00 EGP available |
| Admin | `admin@paylink.local` | Admin |
| Support | `support@paylink.local` | Support |

## Swagger

Open http://localhost:8080/docs, call `POST /auth/login`, and every call after that sends the
cookie.

## Hurl

[Hurl](https://hurl.dev) runs the `.hurl` files here: plain-text request flows anyone can rerun.

Install it once: `brew install hurl` (macOS), `winget install hurl` (Windows),
`cargo install hurl`, or `nix shell nixpkgs#hurl`.

```bash
hurl --test --variable host=http://localhost:8080 manual/*.hurl
```

| File | Flow |
|---|---|
| `pay-a-bill.hurl` | Sara's payment from `docs/RULES.md` end to end: login, wallet 500.00 → 147.50, ElectroCo inquiry (350.00 + 2.50 fee), payment to `COMPLETED`, idempotent replay, history and admin trace. |
| `demo.md` | The 8-minute Phase 2 demo script: happy path, failed/refunded payment, support trace and deploy. |
