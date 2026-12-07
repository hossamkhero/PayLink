import subprocess
import sys


def test_the_engine_knows_every_table_even_if_no_one_imported_the_models() -> None:
    # A fresh interpreter, as in the running app: only accounts code has been imported.
    code = (
        "from paylink.accounts import service\n"
        "from paylink.shared.db import Base, get_engine\n"
        "get_engine()\n"
        "assert 'biller' in Base.metadata.tables, sorted(Base.metadata.tables)\n"
    )

    subprocess.run([sys.executable, "-c", code], check=True)
