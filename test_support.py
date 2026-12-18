"""Configure isolated persistent stores before importing application modules in tests."""

import os
import tempfile
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parent
LIVE_SQLITE_PATH = (REPOSITORY_ROOT / "data" / "hyperlocal.db").resolve()
LIVE_CHROMA_PATH = (REPOSITORY_ROOT / "data" / "chroma_db").resolve()
_TEST_DATA_ROOT = Path(tempfile.mkdtemp(prefix="skillswap-tests-")).resolve()
TEST_SQLITE_PATH = _TEST_DATA_ROOT / "hyperlocal.db"
TEST_CHROMA_PATH = _TEST_DATA_ROOT / "chroma_db"

if TEST_SQLITE_PATH.resolve() == LIVE_SQLITE_PATH or TEST_CHROMA_PATH.resolve() == LIVE_CHROMA_PATH:
    raise RuntimeError("Test storage paths must not resolve to live application data.")

os.environ["SKILLSWAP_TEST_MODE"] = "1"
os.environ["SKILLSWAP_SQLITE_PATH"] = str(TEST_SQLITE_PATH)
os.environ["SKILLSWAP_CHROMA_PATH"] = str(TEST_CHROMA_PATH)
