import importlib.util
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

MODULE_PATH = ROOT / "scripts" / "check_database_ig_line_replies.py"


def _load_smoke_module():
    assert MODULE_PATH.exists(), "database IG smoke module is missing"
    spec = importlib.util.spec_from_file_location("check_database_ig_line_replies", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_classify_crawl_result_distinguishes_content_and_fallback():
    module = _load_smoke_module()

    assert module.classify_crawl_result(("author", "餐廳貼文正文", {})) == "content"
    assert module.classify_crawl_result(("unknown_user", "Unknown", {})) == "fallback"
    assert module.classify_crawl_result(None) == "malformed"


def test_normalize_ig_url_removes_tracking_query():
    module = _load_smoke_module()

    assert module.normalize_ig_url(
        "https://www.instagram.com/reel/C7svtefPrPd/?igsh=tracking"
    ) == "https://www.instagram.com/reel/C7svtefPrPd/"
    assert module.normalize_ig_url(
        "https://www.instagram.com/p/C3SA9RAL-a9/?utm_source=copy"
    ) == "https://www.instagram.com/p/C3SA9RAL-a9/"
