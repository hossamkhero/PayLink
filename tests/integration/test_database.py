from sqlalchemy import text
from sqlalchemy.orm import Session


def test_migrations_seed_the_legal_transitions(db: Session) -> None:
    count = db.execute(text("SELECT count(*) FROM payment_transition_rule")).scalar()

    assert count == 9


def test_migrations_seed_the_limit_policies(db: Session) -> None:
    rows = db.execute(text("SELECT verification_level, daily_limit FROM limit_policy")).all()

    assert {level: str(limit) for level, limit in rows} == {
        "BASIC": "5000.00",
        "VERIFIED": "30000.00",
    }
