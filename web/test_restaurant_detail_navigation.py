from pathlib import Path
import re


ROOT = Path(__file__).resolve().parent
TEMPLATE = ROOT / "templates" / "restaurant_detail.html"


def _css_rule(source, selector):
    match = re.search(rf"{re.escape(selector)}\s*\{{([^}}]*)\}}", source)
    assert match, f"missing CSS rule: {selector}"
    return match.group(1)


def test_bottom_actions_are_fixed_to_the_viewport():
    source = TEMPLATE.read_text(encoding="utf-8")
    page_rule = _css_rule(source, ".page")
    cta_rule = _css_rule(source, ".ctabar")

    assert "position: fixed" in cta_rule
    assert "bottom: 0" in cta_rule
    assert "left: 50%" in cta_rule
    assert "transform: translateX(-50%)" in cta_rule
    assert "padding-bottom: calc(78px" in page_rule


def test_anchor_click_marks_the_button_active_before_scrolling():
    source = TEMPLATE.read_text(encoding="utf-8")
    nav_script = source.split('var snav = document.getElementById("snav");', 1)[1]
    click_handler = nav_script.split('btn.addEventListener("click", function () {', 1)[1]
    click_handler = click_handler.split("});", 1)[0]

    assert "function setActiveNav(btn)" in nav_script
    assert click_handler.index("setActiveNav(btn)") < click_handler.index(
        "target.scrollIntoView"
    )


def test_scroll_spy_uses_element_positions_instead_of_window_scroll_offset():
    source = TEMPLATE.read_text(encoding="utf-8")
    nav_script = source.split('var snav = document.getElementById("snav");', 1)[1]

    assert "getBoundingClientRect()" in nav_script
    assert "window.scrollY + 120" not in nav_script


def test_clicked_anchor_stays_active_until_the_user_scrolls_again():
    source = TEMPLATE.read_text(encoding="utf-8")
    nav_script = source.split('var snav = document.getElementById("snav");', 1)[1]

    assert "pendingNavTimer" not in nav_script
    assert 'window.addEventListener("touchstart", resumeScrollSpy' in nav_script
    assert 'window.addEventListener("wheel", resumeScrollSpy' in nav_script
