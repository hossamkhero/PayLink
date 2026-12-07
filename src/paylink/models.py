"""Imports every module's models, so Base.metadata knows every table (Alembic, tests)."""

from paylink.accounts import models as accounts  # noqa: F401
from paylink.catalog import models as catalog  # noqa: F401
from paylink.fees import models as fees  # noqa: F401
from paylink.integrations import models as integrations  # noqa: F401
from paylink.notifications import models as notifications  # noqa: F401
from paylink.payments import models as payments  # noqa: F401
from paylink.reconciliation import models as reconciliation  # noqa: F401
from paylink.shared import models as shared  # noqa: F401
