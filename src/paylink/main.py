"""FastAPI application entrypoint."""

from fastapi import FastAPI

from paylink.accounts.api import router as accounts_router
from paylink.catalog.api import router as catalog_router
from paylink.fees.api import router as fees_router
from paylink.fraud.api import router as fraud_router
from paylink.integrations.api import router as integrations_router
from paylink.notifications.api import router as notifications_router
from paylink.payments.api import router as payments_router
from paylink.reconciliation.api import router as reconciliation_router
from paylink.shared import errors

routers = [
    accounts_router,
    catalog_router,
    payments_router,
    integrations_router,
    fees_router,
    notifications_router,
    fraud_router,
    reconciliation_router,
]


def create_app() -> FastAPI:
    app = FastAPI(title="PayLink", version="0.1.0")

    errors.install(app)

    @app.get("/health", tags=["ops"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    for router in routers:
        app.include_router(router)

    return app


app = create_app()
