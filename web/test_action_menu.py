from pathlib import Path
import re


ROOT = Path(__file__).resolve().parent
V2_TEMPLATE = ROOT / "templates" / "test_v2.html"


def _css_rule(source, selector):
    match = re.search(rf"{re.escape(selector)}\s*\{{([^}}]*)\}}", source)
    assert match, f"missing CSS rule: {selector}"
    return match.group(1)


def test_disabled_poll_button_stays_hidden_when_action_menu_is_closed():
    source = V2_TEMPLATE.read_text(encoding="utf-8")
    disabled_rule = _css_rule(source, '.floating-action[aria-disabled="true"]')
    open_disabled_rule = _css_rule(
        source,
        'body.action-menu-open .floating-action[aria-disabled="true"]',
    )

    # A disabled action must inherit the closed menu's opacity/transform.
    assert "opacity" not in disabled_rule
    assert "transform" not in disabled_rule
    assert "opacity: 0.45" in open_disabled_rule
