import hashlib

from hoja_place_core.urls import SourceIdentity, normalize_source_url


def test_instagram_tracking_parameters_are_removed():
    tagged = normalize_source_url(
        " https://WWW.Instagram.com/p/ABC/?igsh=abc&utm_source=share "
    )
    clean = normalize_source_url("https://instagram.com/p/ABC/")

    assert tagged.normalized_url == clean.normalized_url
    assert tagged.url_hash == clean.url_hash
    assert tagged.provider == "instagram"
    assert tagged.original_url == (
        "https://WWW.Instagram.com/p/ABC/?igsh=abc&utm_source=share"
    )


def test_uppercase_scheme_and_host_are_normalized():
    identity = normalize_source_url("HTTPS://WWW.Instagram.com/p/ABC")

    assert identity.provider == "instagram"
    assert identity.normalized_url == "https://instagram.com/p/ABC/"


def test_google_maps_keeps_functional_query_place_id():
    identity = normalize_source_url(
        "https://www.google.com/maps/search/Cafe?query_place_id=abc"
        "&utm_campaign=social"
    )

    assert identity.provider == "google_maps"
    assert identity.normalized_url == (
        "https://google.com/maps/search/Cafe/?query_place_id=abc"
    )


def test_query_order_is_stable_and_fragment_is_removed():
    first = normalize_source_url(
        "https://example.com/path//to/?z=last&a=first#comments"
    )
    second = normalize_source_url("https://example.com/path/to?a=first&z=last")

    assert first.normalized_url == "https://example.com/path/to/?a=first&z=last"
    assert first.normalized_url == second.normalized_url
    assert first.url_hash == second.url_hash


def test_provider_mapping_includes_facebook_short_links_and_unknown_hosts():
    assert normalize_source_url("https://www.facebook.com/share/x").provider == "facebook"
    assert normalize_source_url("https://fb.watch/abc").provider == "facebook"
    assert normalize_source_url("https://fb.me/abc").provider == "facebook"
    assert normalize_source_url("https://maps.app.goo.gl/abc").provider == "google_maps"
    assert normalize_source_url("https://other.example/x").provider == "other.example"
    assert normalize_source_url("").provider == "unknown"


def test_provider_mapping_accepts_legitimate_subdomains_not_suffix_lookalikes():
    assert normalize_source_url("https://m.facebook.com/post").provider == "facebook"
    assert normalize_source_url("https://maps.google.com/maps").provider == "google_maps"
    assert normalize_source_url("https://notfacebook.com/post").provider == "notfacebook.com"
    assert normalize_source_url("https://google.com.evil.example/maps").provider == (
        "google.com.evil.example"
    )


def test_ipv6_authority_remains_valid_and_idempotent():
    first = normalize_source_url("https://[::1]:8443/a")
    second = normalize_source_url(first.normalized_url)

    assert first.normalized_url == "https://[::1]:8443/a/"
    assert second.normalized_url == first.normalized_url
    assert second.url_hash == first.url_hash


def test_url_hash_is_sha256_of_normalized_url():
    identity = normalize_source_url("https://example.com")

    assert identity.url_hash == hashlib.sha256(
        identity.normalized_url.encode("utf-8")
    ).hexdigest()
    assert isinstance(identity, SourceIdentity)


def test_instagram_share_dlrf_parameter_is_tracking_noise():
    shared = normalize_source_url("https://www.instagram.com/reel/Deoa3fXRGCb/?dlrf=MW9kemdteXB3Zmw4eA==")

    assert shared.normalized_url == "https://instagram.com/reel/Deoa3fXRGCb/"


def test_place_key_gives_each_place_in_one_post_its_own_source():
    post = "https://www.instagram.com/reel/ABC/?igsh=x"
    plain = normalize_source_url(post)
    hotel = normalize_source_url(post, place_key="ChIJhotel")
    bar = normalize_source_url(post, place_key="ChIJbar")

    assert len({plain.url_hash, hotel.url_hash, bar.url_hash}) == 3
    assert hotel.url_hash == normalize_source_url("https://instagram.com/reel/ABC/", place_key="ChIJhotel").url_hash
    assert hotel.normalized_url == "https://instagram.com/reel/ABC/#place=ChIJhotel"
    assert hotel.original_url == post
