from copy import deepcopy
from io import BytesIO
from types import SimpleNamespace

import pytest
import requests
from PIL import Image

from test_portraits import responses, resolver
from wiki_philosopher_bot.portrait_post_preview import (
    caption_length, prepare_portrait_post_preview, verify_preview_payload,
)
from wiki_philosopher_bot.portraits import download_portrait
from wiki_philosopher_bot.presentation import prepare_philosopher_message


def entry(summary="Biography & context."):
    return {"title": "Example person", "display_title": "Example <person>",
            "summary": {"text": summary}, "wikidata": {"qid": "Q1", "birth_year": 1900},
            "external_links": {"wikiquote": "https://en.wikiquote.org/wiki/Example_person"}}


def fake_download(metadata, folder, data=None):
    if data is None:
        buffer = BytesIO()
        Image.new("RGB", (16, 16)).save(buffer, format="JPEG")
        data = buffer.getvalue()

    class Response:
        status_code = 200
        headers = {"Content-Type": "image/jpeg"}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def iter_content(self, size):
            yield data

    return download_portrait(metadata, folder, session=SimpleNamespace(get=lambda *a, **k: Response()))


def test_photo_preserves_production_html_and_freezes_asset(responses, tmp_path):
    record = entry()
    quote = {"text": "Question < answer & reply.", "source": {"type": "wikiquote"}}
    preview = prepare_portrait_post_preview(record, quote, resolver(responses), tmp_path,
                                            download=fake_download, destination="test-channel")
    payload = preview["payload"]
    assert payload["mode"] == "photo"
    assert payload["caption_html"].startswith(prepare_philosopher_message(record, quote).message_text + "\n\n")
    assert "Alice &amp; Bob" in payload["attribution_html"]
    assert "CC-BY-4.0" in payload["attribution_html"]
    assert 'href="https://commons.wikimedia.org/wiki/File:Redirected.jpg"' in payload["attribution_html"]
    assert verify_preview_payload(payload, tmp_path)
    for field in ("destination", "caption_html", "attribution_html", "portrait", "mode"):
        altered = deepcopy(payload)
        altered[field] = "changed"
        with pytest.raises(ValueError, match="fingerprint"):
            verify_preview_payload(altered, tmp_path)
    path = tmp_path / payload["media"]["filename"]
    original = path.read_bytes()
    path.write_bytes(b"x" + original[1:])
    with pytest.raises(ValueError, match="bytes"):
        verify_preview_payload(payload, tmp_path)
    path.unlink()
    with pytest.raises(OSError):
        verify_preview_payload(payload, tmp_path)


@pytest.mark.parametrize("case", ["missing", "ambiguous", "overlong", "download_failed", "invalid_media"])
def test_text_fallback_is_exact_production_message(responses, tmp_path, case):
    from test_portraits import claim

    record = entry("x" * 1100 if case == "overlong" else "Biography")
    claims = responses[0]["entities"]["Q1"]["claims"]
    if case == "missing":
        claims.clear()
    elif case == "ambiguous":
        claims["P18"].append(claim("Another.jpg"))

    def download(metadata, folder):
        if case == "download_failed":
            raise requests.Timeout("fixture timeout")
        if case == "invalid_media":
            return fake_download(metadata, folder, b"broken JPEG")
        pytest.fail("download must not run for this fallback")

    preview = prepare_portrait_post_preview(record, None, resolver(responses), tmp_path, download=download)
    assert preview["payload"]["mode"] == "text"
    assert preview["payload"]["message_html"] == prepare_philosopher_message(record).message_text
    assert preview["fallback_reason"]
    assert verify_preview_payload(preview["payload"], tmp_path) is None


def test_caption_boundary_counts_rendered_utf16(responses, tmp_path):
    assert caption_length("<b>&lt;&amp;😀</b>") == 4
    with pytest.raises(ValueError):
        caption_length("<b>&nbsp;</b>")
    with pytest.raises(ValueError):
        caption_length("<b>text</i>")
    baseline = prepare_portrait_post_preview(entry("x"), None, resolver(deepcopy(responses)),
                                             tmp_path, download=fake_download)
    remaining = 1024 - baseline["caption_length_utf16"]
    for extra, expected in [(remaining, "photo"), (remaining + 1, "text")]:
        result = prepare_portrait_post_preview(entry("x" * (extra + 1)), None,
                                               resolver(deepcopy(responses)), tmp_path,
                                               download=fake_download)
        assert result["payload"]["mode"] == expected
        assert result["caption_length_utf16"] == 1024 + extra - remaining
