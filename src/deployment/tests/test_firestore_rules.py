"""The rules must keep every client out of Firestore, and the browser must have no reason to need them.
A static check: evaluating the rules needs the Firebase emulator (see docs/privacy-analytics.md)."""
import json
import re
from pathlib import Path

FIRESTORE = Path(__file__).parents[1] / "firestore"
FRONTEND = Path(__file__).parents[2] / "frontend" / "src"


def test_no_client_can_read_or_write_any_document():
    rules = re.sub(r"//.*", "", (FIRESTORE / "firestore.rules").read_text(encoding="utf-8"))
    assert re.findall(r"allow\s+([^;]+);", rules) == ["read, write: if false"]
    assert "match /{document=**}" in rules and rules.count("{") == rules.count("}")


def test_the_firebase_config_points_at_these_rules():
    config = json.loads((FIRESTORE / "firebase.json").read_text(encoding="utf-8"))
    assert (FIRESTORE / config["firestore"]["rules"]).is_file()


def test_the_browser_never_opens_firestore_itself():
    code = [p for p in FRONTEND.rglob("*") if p.suffix in (".js", ".jsx", ".mjs")]
    assert code and not [p.name for p in code if "firebase/firestore" in p.read_text(encoding="utf-8")]
