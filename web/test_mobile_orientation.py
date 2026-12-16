from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parent
V2_TEMPLATE = ROOT / "templates" / "test_v2.html"


def _extract_js_function(source, name):
    marker = f"function {name}("
    assert marker in source
    start = source.index(marker)
    brace_start = source.index("{", start)
    depth = 0
    for index in range(brace_start, len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[start:index + 1]
    raise AssertionError(f"unterminated JavaScript function: {name}")


def test_mobile_orientation_uses_physical_screen_before_keyboard_viewport():
    source = V2_TEMPLATE.read_text(encoding="utf-8")
    orientation_function = _extract_js_function(source, "isViewportLandscape")
    script = f"""
{orientation_function}
function check(label, windowState, expected) {{
    global.window = windowState;
    const actual = isViewportLandscape();
    if (actual !== expected) {{
        throw new Error(`${{label}}: expected ${{expected}}, got ${{actual}}`);
    }}
}}
check("portrait keyboard", {{
    innerWidth: 375,
    innerHeight: 300,
    screen: {{ width: 375, height: 667, orientation: {{ type: "portrait-primary" }} }},
    matchMedia: () => ({{ matches: true }})
}}, false);
check("physical landscape", {{
    innerWidth: 667,
    innerHeight: 375,
    screen: {{ width: 667, height: 375, orientation: {{ type: "landscape-primary" }} }},
    matchMedia: () => ({{ matches: true }})
}}, true);
check("legacy iOS landscape", {{
    orientation: 90,
    innerWidth: 667,
    innerHeight: 375,
    screen: {{ width: 375, height: 667 }},
    matchMedia: () => ({{ matches: false }})
}}, true);
check("media fallback", {{
    innerWidth: 667,
    innerHeight: 375,
    matchMedia: () => ({{ matches: true }})
}}, true);
"""
    subprocess.run(["node", "-e", script], check=True)
