import pytest

from app.core.config import asyncpg_url

NEON = "postgresql://alex:AbC123dEf@ep-cool-darkness-a1b2c3d4.ap-southeast-1.aws.neon.tech/neondb"


@pytest.mark.parametrize(
    ("url", "expected", "connect_args"),
    [
        (
            f"{NEON}?sslmode=require&channel_binding=require",
            "postgresql+asyncpg://alex:AbC123dEf@ep-cool-darkness-a1b2c3d4.ap-southeast-1.aws.neon.tech/neondb",
            {"ssl": "require"},
        ),
        ("postgres://u:p@localhost:5432/db", "postgresql+asyncpg://u:p@localhost:5432/db", {}),
        (
            "postgresql+asyncpg://u:p@localhost/db?sslmode=disable",
            "postgresql+asyncpg://u:p@localhost/db",
            {"ssl": "disable"},
        ),
        (
            "postgresql://u:p%40ss@h/db?application_name=ns",
            "postgresql+asyncpg://u:p%40ss@h/db?application_name=ns",
            {},
        ),
    ],
)
def test_database_url_as_neon_prints_it(url, expected, connect_args):
    assert asyncpg_url(url) == (expected, connect_args)
