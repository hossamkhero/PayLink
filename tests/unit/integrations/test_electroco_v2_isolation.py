"""Change-request isolation check: ElectroCo API v2 details stay inside its adapter folder."""

from pathlib import Path

SRC_ROOT = Path(__file__).resolve().parents[3] / "src" / "paylink"
ALLOWED_DIR = SRC_ROOT / "integrations" / "electroco"

# Wire-level tokens introduced by ElectroCo API v2 (brief §2.4).
V2_TOKENS = (
    "amount_piasters",
    "X-ElectroCo-Signature",
    "X-ElectroCo-Key",
    "/v2/bills",
)


def test_electroco_v2_contract_is_isolated_to_electroco_adapter() -> None:
    leaks: list[str] = []

    for path in SRC_ROOT.rglob("*.py"):
        if ALLOWED_DIR in path.parents:
            continue

        text = path.read_text(encoding="utf-8")

        for token in V2_TOKENS:
            if token in text:
                leaks.append(f"{path.relative_to(SRC_ROOT)}: contains {token!r}")

    assert leaks == [], "ElectroCo v2 details leaked outside integrations/electroco:\n" + "\n".join(
        leaks
    )
