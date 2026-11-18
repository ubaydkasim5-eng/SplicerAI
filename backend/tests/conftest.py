import os

# Never read backend/.env in tests: a real key there would make the suite spend live API requests.
os.environ["SPLICER_DOTENV"] = "0"

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh_settings():
    """Settings are cached; a test that changes an env var must not leak it into the next."""
    from app.config import get_settings
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
