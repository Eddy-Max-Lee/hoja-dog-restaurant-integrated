import io
import subprocess
import sys
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import image_ocr


def _png(width=40, height=20, mode="RGB"):
    out = io.BytesIO()
    Image.new(mode, (width, height), "white").save(out, format="PNG")
    return out.getvalue()


def _fail(_image):
    raise RuntimeError("engine down")


def test_normalize_image_downscales_large_photos_to_jpeg():
    normalized = image_ocr.normalize_image(_png(4000, 3000))
    with Image.open(io.BytesIO(normalized)) as image:
        assert image.format == "JPEG"
        assert max(image.size) == image_ocr.MAX_SIDE


def test_normalize_image_flattens_transparency():
    normalized = image_ocr.normalize_image(_png(10, 10, mode="RGBA"))
    with Image.open(io.BytesIO(normalized)) as image:
        assert image.mode == "RGB"


def test_read_image_text_rejects_non_images_without_calling_engines():
    calls = []
    result = image_ocr.read_image_text(b"not an image", vision_reader=calls.append, tesseract_reader=calls.append)
    assert result["status"] == "invalid"
    assert calls == []


def test_read_image_text_prefers_vision_and_keeps_japanese():
    result = image_ocr.read_image_text(
        _png(),
        vision_reader=lambda _image: "ゆふいんベアーズ\n大分県由布市湯布院町川上1503-3\n",
        tesseract_reader=_fail,
    )
    assert result["status"] == "completed"
    assert result["engine"] == image_ocr.vision_model()
    assert result["text"] == "ゆふいんベアーズ\n大分県由布市湯布院町川上1503-3"
    assert len(result["digest"]) == 64


def test_read_image_text_falls_back_to_tesseract():
    result = image_ocr.read_image_text(_png(), vision_reader=_fail, tesseract_reader=lambda _image: "光復小籠包")
    assert result == {**result, "status": "completed", "engine": "tesseract", "text": "光復小籠包"}


def test_read_image_text_maps_no_text_marker_to_empty():
    result = image_ocr.read_image_text(_png(), vision_reader=lambda _image: "[無文字]", tesseract_reader=_fail)
    assert result["status"] == "empty"
    assert result["text"] == ""


def test_read_image_text_reports_unavailable_when_every_engine_fails():
    result = image_ocr.read_image_text(_png(), vision_reader=_fail, tesseract_reader=_fail)
    assert result["status"] == "unavailable"


def test_read_image_text_truncates_long_transcripts():
    result = image_ocr.read_image_text(_png(), vision_reader=lambda _image: "字" * 9000, tesseract_reader=_fail)
    assert len(result["text"]) == image_ocr.MAX_TEXT_CHARS


def test_tesseract_languages_uses_only_installed_packs():
    def runner(_cmd, **_kwargs):
        return subprocess.CompletedProcess(_cmd, 0, stdout=b"List of available languages (3):\nchi_tra\neng\nosd\n")

    assert image_ocr.tesseract_languages(runner) == "chi_tra+eng"


def test_tesseract_languages_empty_when_binary_missing():
    def runner(_cmd, **_kwargs):
        raise FileNotFoundError("tesseract")

    assert image_ocr.tesseract_languages(runner) == ""
