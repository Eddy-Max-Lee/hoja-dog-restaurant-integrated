from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parent
V2_TEMPLATE = ROOT / "templates" / "test_v2.html"
V1_TEMPLATE = ROOT / "templates" / "test_v1.html"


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


def test_v2_map_supports_confirmed_long_press_center_selection():
    source = V2_TEMPLATE.read_text(encoding="utf-8")

    required_fragments = (
        "MAP_LONG_PRESS_MS = 650",
        "MAP_LONG_PRESS_MOVE_TOLERANCE_PX = 10",
        "MAP_MARKER_EXCLUSION_RADIUS_PX = 28",
        "new google.maps.OverlayView()",
        'addEventListener("pointerdown"',
        'addEventListener("pointermove"',
        'addEventListener("pointerup"',
        'addEventListener("pointercancel"',
        "isPointNearRestaurantMarker",
        "設為中心點？",
        'okButton.textContent = "OK"',
        "ensureCenterMarker",
        "setCenterPoint(lat, lng, { save: true, refresh: true })",
    )
    for fragment in required_fragments:
        assert fragment in source


def test_legacy_v1_map_does_not_install_long_press_center_selection():
    source = V1_TEMPLATE.read_text(encoding="utf-8")

    assert "MAP_LONG_PRESS_MS" not in source
    assert "isPointNearRestaurantMarker" not in source


def test_popup_pointerdown_does_not_close_popup_or_start_long_press():
    source = V2_TEMPLATE.read_text(encoding="utf-8")
    pointerdown = source.split('mapEl.addEventListener("pointerdown"', 1)[1]
    pointerdown = pointerdown.split('mapEl.addEventListener("pointermove"', 1)[0]

    assert 'closest(".center-confirm-popup")' in pointerdown
    assert "closeCenterConfirmInfoWindow();" not in pointerdown
    assert pointerdown.index('closest(".center-confirm-popup")') < pointerdown.index(
        "mapLongPressPointerId = event.pointerId"
    )


def test_manual_center_survives_web_direct_location_refresh():
    source = V2_TEMPLATE.read_text(encoding="utf-8")

    assert "let hasResolvedInitialWebCenter = isLocationLinkMode;" in source
    assert "if (!isLocationLinkMode && !hasResolvedInitialWebCenter)" in source
    assert "hasResolvedInitialWebCenter = true;\n                ensureCenterMarker();" in source


def test_info_window_reference_is_cleared_for_every_close_path():
    source = V2_TEMPLATE.read_text(encoding="utf-8")

    assert 'infoWindow.addListener("close",' in source
    assert 'infoWindow.addListener("closeclick",' not in source


def test_google_poi_keeps_native_popup_and_injects_center_action():
    source = V2_TEMPLATE.read_text(encoding="utf-8")

    assert "GOOGLE_POI_CLICK_TTL_MS = 4000" in source
    assert "new MutationObserver" in source
    assert 'if (event && event.placeId && event.latLng)' in source
    assert "pendingGooglePoiCenter" in source
    assert 'className = "google-poi-center-addon"' in source
    assert 'ariaLabel = "設為中心點"' in source
    assert "event.stop()" not in source
    assert 'importLibrary("places")' not in source
    assert "fetchFields(" not in source


def test_google_poi_web_component_popup_does_not_require_an_anchor_link():
    source = V2_TEMPLATE.read_text(encoding="utf-8")
    attachment = source.split("function tryAttachGooglePoiCenterAction", 1)[1]
    attachment = attachment.split("function installGooglePoiInfoWindowObserver", 1)[0]

    assert 'querySelectorAll("a[href]")' not in attachment
    assert "nativeWindow.appendChild(addon);" in attachment
    assert "position: absolute;" in source.split(".google-poi-center-addon {", 1)[1].split("}", 1)[0]


def test_google_poi_center_action_has_one_time_guidance():
    source = V2_TEMPLATE.read_text(encoding="utf-8")

    assert 'GOOGLE_POI_CENTER_TIP_STORAGE_KEY = "hoja_google_poi_center_tip_seen_v1"' in source
    assert 'tip.textContent = "點這裡設為中心點"' in source
    assert "localStorage.getItem(GOOGLE_POI_CENTER_TIP_STORAGE_KEY)" in source
    assert 'localStorage.setItem(GOOGLE_POI_CENTER_TIP_STORAGE_KEY, "1")' in source


def test_empty_map_confirmation_is_compact_and_headerless():
    source = V2_TEMPLATE.read_text(encoding="utf-8")

    assert 'content.className = "center-confirm-popup"' in source
    assert 'closeButton.className = "center-confirm-close"' in source
    assert 'closeButton.textContent = "×"' in source
    assert "headerDisabled: true" in source
    assert ".center-confirm-popup {\n            display: flex;" in source
    assert "min-width: 150px" not in source
    ok_button_css = source.split(".center-confirm-ok {", 1)[1].split("}", 1)[0]
    assert "width: 100%" not in ok_button_css


def test_google_poi_action_matches_the_clicked_info_window_anchor():
    source = V2_TEMPLATE.read_text(encoding="utf-8")
    distance_function = _extract_js_function(
        source, "googlePoiInfoWindowAnchorDistanceSquared"
    )
    matches_function = _extract_js_function(source, "googlePoiInfoWindowMatchesLatLng")
    find_function = _extract_js_function(source, "findGooglePoiInfoWindowForCandidate")
    script = f"""
const GOOGLE_POI_ANCHOR_TOLERANCE_PX = 36;
const mapEl = {{ getBoundingClientRect: () => ({{ left: 10, top: 20 }}) }};
const document = {{ getElementById: () => mapEl }};
const mapProjectionOverlay = {{
    getProjection: () => ({{ fromLatLngToContainerPixel: (latLng) => latLng.pixel }})
}};
function infoWindowAt(clientX, clientY) {{
    const tail = {{
        getBoundingClientRect: () => ({{ left: clientX - 5, width: 10, bottom: clientY }})
    }};
    return {{
        querySelector: () => null,
        closest: () => ({{ querySelector: () => tail }})
    }};
}}
{distance_function}
{matches_function}
{find_function}
const oldWindow = infoWindowAt(330, 420);
const clickedWindow = infoWindowAt(312, 420);
const candidate = {{ pixel: {{ x: 300, y: 400 }} }};
if (findGooglePoiInfoWindowForCandidate([oldWindow, clickedWindow], candidate) !== clickedWindow) {{
    throw new Error("selected stale POI InfoWindow");
}}
"""
    subprocess.run(["node", "-e", script], check=True)


def test_google_poi_attachment_rejects_stale_click_generations():
    source = V2_TEMPLATE.read_text(encoding="utf-8")

    assert "let googlePoiClickGeneration = 0;" in source
    assert "candidate.generation !== generation" in source
    assert "generation: ++googlePoiClickGeneration" in source
    scheduler = source.split("function scheduleGooglePoiCenterAction", 1)[1]
    scheduler = scheduler.split("function tryAttachGooglePoiCenterAction", 1)[0]
    assert "candidate.generation !== generation" in scheduler
    assert scheduler.index("candidate.generation !== generation") < scheduler.index(
        "clearTimeout(googlePoiAttachTimer)"
    )
    attachment = source.split("function tryAttachGooglePoiCenterAction", 1)[1]
    attachment = attachment.split("function installGooglePoiInfoWindowObserver", 1)[0]
    animation_frame = attachment.split("requestAnimationFrame(() => {", 1)[1]
    animation_frame = animation_frame.split("});", 1)[0]
    assert "if (pendingGooglePoiCenter !== candidate)" in animation_frame
