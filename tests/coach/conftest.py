import pytest


@pytest.fixture(scope="session")
def settings():
    from iaserver.core.settings import Settings

    return Settings(_env_file=None)
