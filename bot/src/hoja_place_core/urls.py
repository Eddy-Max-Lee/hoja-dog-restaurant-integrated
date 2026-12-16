"""Canonical identities for URLs used as place-import sources."""

from dataclasses import dataclass
import hashlib
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit


@dataclass(frozen=True)
class SourceIdentity:
    provider: str
    original_url: str
    normalized_url: str
    url_hash: str


_TRACKING_KEYS = {
    "igsh",
    "dlrf",
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "fbclid",
    "gclid",
}


def _provider_for_host(host: str) -> str:
    if not host:
        return "unknown"
    if host == "instagram.com" or host.endswith(".instagram.com"):
        return "instagram"
    if host == "facebook.com" or host.endswith(".facebook.com"):
        return "facebook"
    if host in {"fb.watch", "fb.me"}:
        return "facebook"
    if (
        host == "google.com"
        or host.endswith(".google.com")
        or host == "google.com.tw"
        or host.endswith(".google.com.tw")
        or host == "maps.app.goo.gl"
    ):
        return "google_maps"
    return host


def normalize_source_url(raw_url: str, place_key: str = "") -> SourceIdentity:
    """Return a stable identity for a source URL without making network calls.

    ``place_key`` distinguishes the places of one multi-place post; without it
    every place in the post would resolve to whichever was imported first.
    """
    original_url = str(raw_url or "").strip()
    if not original_url:
        normalized_url = ""
        return SourceIdentity(
            provider="unknown",
            original_url=original_url,
            normalized_url=normalized_url,
            url_hash=hashlib.sha256(normalized_url.encode("utf-8")).hexdigest(),
        )

    parse_input = original_url
    if not parse_input.lower().startswith(("http://", "https://", "//")):
        parse_input = "https://" + parse_input
    parsed = urlsplit(parse_input)
    host = (parsed.hostname or "").lower()
    while host.startswith("www."):
        host = host[4:]

    # Rebuild the authority from the normalized host while retaining a port.
    netloc = f"[{host}]" if ":" in host else host
    if parsed.port is not None:
        netloc = f"{netloc}:{parsed.port}"

    path_parts = [part for part in parsed.path.split("/") if part]
    path = "/" + "/".join(path_parts) if path_parts else "/"
    if path != "/":
        path += "/"

    query_pairs = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key.lower() not in _TRACKING_KEYS
    ]
    query_pairs.sort()
    query = urlencode(query_pairs, doseq=True)
    fragment = f"place={quote(str(place_key).strip(), safe='')}" if str(place_key or "").strip() else ""
    normalized_url = urlunsplit(("https", netloc, path, query, fragment))
    return SourceIdentity(
        provider=_provider_for_host(host),
        original_url=original_url,
        normalized_url=normalized_url,
        url_hash=hashlib.sha256(normalized_url.encode("utf-8")).hexdigest(),
    )
