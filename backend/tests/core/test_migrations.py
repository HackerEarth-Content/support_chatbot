"""The database at `alembic upgrade head` must match core/orm.py exactly.

Fails when the ORM changed without `alembic revision --autogenerate`, or a revision is unapplied.
"""

from pathlib import Path

from alembic import command
from alembic.config import Config

_ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


def test_migrations_match_orm():
    command.check(Config(_ALEMBIC_INI))
