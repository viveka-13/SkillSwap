import os
import subprocess
import sys
from pathlib import Path

import pytest

import test_support  # noqa: F401


REPOSITORY_ROOT = Path(__file__).resolve().parent


@pytest.mark.parametrize("secret", [None, "too-short"])
def test_non_test_app_import_rejects_missing_or_short_secret(tmp_path, secret):
    env = os.environ.copy()
    env.pop("SKILLSWAP_TEST_MODE", None)
    env.pop("SECRET_KEY", None)
    env.update(
        {
            "PYTHON_DOTENV_DISABLED": "1",
            "SKILLSWAP_SQLITE_PATH": str(tmp_path / "hyperlocal.db"),
            "SKILLSWAP_CHROMA_PATH": str(tmp_path / "chroma_db"),
            "SKILLSWAP_SKIP_STARTUP_MUTATIONS": "1",
        }
    )
    if secret is not None:
        env["SECRET_KEY"] = secret

    result = subprocess.run(
        [sys.executable, "-c", "import main"],
        cwd=REPOSITORY_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert result.returncode != 0
    assert "SECRET_KEY must be set to at least 32 characters" in result.stderr


def test_non_test_app_import_accepts_valid_secret(tmp_path):
    env = os.environ.copy()
    env.pop("SKILLSWAP_TEST_MODE", None)
    env.update(
        {
            "PYTHON_DOTENV_DISABLED": "1",
            "SECRET_KEY": "valid-test-only-key-with-more-than-32-characters",
            "SKILLSWAP_SQLITE_PATH": str(tmp_path / "hyperlocal.db"),
            "SKILLSWAP_CHROMA_PATH": str(tmp_path / "chroma_db"),
            "SKILLSWAP_SKIP_STARTUP_MUTATIONS": "1",
        }
    )
    result = subprocess.run(
        [sys.executable, "-c", "import main"],
        cwd=REPOSITORY_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert result.returncode == 0, result.stderr
