"""Asking about a selection: selected text picks the blocks it covers, a text-less area is read by vision and cites
the area itself, the prompt puts the selection first, and only Pro may ask."""

import base64
import io
from typing import Any

import pytest
from PIL import Image
from pydantic import ValidationError

from backend.answering.selection import SelectionIn, covers
from backend.core.config import get_settings
from backend.grounding.validator import EvidenceBlock, validate_segment
from backend.tests.test_api import _ready_doc, _sse
from backend.tests.test_plans import _pro, free  # noqa: F401  (free is a fixture)

pytestmark = pytest.mark.usefixtures("database")

AREA = {"kind": "pdf", "regions": [{"page": 1, "rects": [[72.0, 600.0, 300.0, 700.0]]}]}


def _jpeg() -> str:
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(buf, "JPEG")
    return base64.b64encode(buf.getvalue()).decode()


def test_covers_ignores_layout_but_not_content() -> None:
    block = "Revenue for the third quarter was $4.2 million, up 12% from\nthe second quarter."
    assert covers("REVENUE for the  third quarter was $4.2 million", block)
    assert covers("up 12% from the second quarter. Operating costs fell to $1.1 million.", block)  # spans two
    assert covers("Quarterly Report\n" + block + "\nOperating costs", "the second quarter.")  # block inside selection
    assert not covers("Management expects fourth quarter revenue", block)
    assert not covers("", block)


def test_selection_input_is_checked() -> None:
    assert SelectionIn(text="x", image=_jpeg(), location=AREA).location == {
        **AREA,
        "char_start": None,
        "char_end": None,
    }
    with pytest.raises(ValidationError):
        SelectionIn(image=base64.b64encode(b"<svg/>").decode())  # not a JPEG
    with pytest.raises(ValidationError):
        SelectionIn(image="not base64!")
    with pytest.raises(ValidationError):
        SelectionIn(location={"kind": "pdf", "regions": "everywhere"})
    with pytest.raises(ValidationError):
        SelectionIn(text="x" * 4001)
    assert SelectionIn(text="a\n b", label="page 1").public() == {"label": "page 1", "text": "a b", "area": False}


def test_a_reading_of_an_area_cites_the_area() -> None:
    block = EvidenceBlock(
        "s", "pdf", "Bar chart of revenue by quarter", 1, {"origin": "vision", "fixed_location": AREA}
    )
    v = validate_segment(
        "The chart shows revenue by quarter.", [{"block_id": "s", "quote": "revenue by quarter"}], {"s": block}, 85
    )
    assert v.ok and v.citations[0].location == AREA and v.citations[0].flags == ["ai_vision"]


def _spy(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    from backend.answering import engine
    from backend.llm.providers.fake import FakeProvider

    prompts: list[str] = []
    fake = FakeProvider()

    class Spy:
        model_id = "spy"

        async def stream_json(self, system: str, prompt: str, schema: Any, usage: dict[str, Any], **kw: Any) -> Any:
            prompts.append(prompt)
            async for d in fake.stream_json(system, prompt, schema, usage, **kw):
                yield d

    monkeypatch.setattr(engine, "get_llm", lambda: Spy())
    return prompts


async def test_selected_text_goes_first_and_is_kept_on_the_question(
    client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    prompts = _spy(monkeypatch)
    doc = await _ready_doc(client)
    ask = f"/api/sessions/{doc['sid']}/messages"
    sel = {"text": "Management expects fourth quarter revenue of $4.6 million.", "label": "page 2"}
    r = await client.post(ask, json={"question": "What does this mean?", "selection": sel})
    assert r.status_code == 200 and "event: done" in r.text
    assert _sse(r.text)[0][1]["route"] == "selection"
    sent = prompts[-1]
    first = sent.split("<document_block ")[1]
    assert 'selected="true"' in first and "fourth quarter revenue" in first  # the selected block leads
    assert sent.count('selected="true"') == 1
    assert '<reader_selection where="page 2">\nManagement expects' in sent
    assert "Operating costs" in sent  # the rest of the document still supports the answer
    q = (await client.get(ask)).json()[0]
    assert q["selection"] == {"label": "page 2", "text": sel["text"], "area": False}


async def test_a_textless_area_is_read_by_vision(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    prompts = _spy(monkeypatch)
    doc = await _ready_doc(client)
    ask = f"/api/sessions/{doc['sid']}/messages"
    sel = {"image": _jpeg(), "location": AREA, "label": "page 1"}
    r = await client.post(ask, json={"question": "What is shown here?", "selection": sel})
    assert r.status_code == 200 and "event: done" in r.text
    first = prompts[-1].split("<document_block ")[1]
    assert 'origin="ai_vision" selected="true"' in first and "fake vision" in first
    stored = (await client.get(ask)).json()[0]["selection"]
    assert stored == {"label": "page 1", "text": "", "area": True}  # the picture itself is never stored


async def test_bad_selections_are_refused(client: Any) -> None:
    doc = await _ready_doc(client)
    ask = f"/api/sessions/{doc['sid']}/messages"
    assert (await client.post(ask, json={"question": "q", "selection": {"label": "x"}})).status_code == 422  # empty
    await client.post(ask, json={"question": "What was third quarter revenue?"})
    answer = (await client.get(ask)).json()[1]
    body = {"rewrite_of": answer["id"], "style": "shorter", "selection": {"text": "Revenue"}}
    assert (await client.post(ask, json=body)).status_code == 422


async def test_only_pro_may_ask_about_a_selection(client: Any, free: None, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(get_settings(), "free_models", [get_settings().default_model])
    doc = await _ready_doc(client)
    ask = f"/api/sessions/{doc['sid']}/messages"
    body = {"question": "What does this mean?", "selection": {"text": "fourth quarter revenue"}}
    r = await client.post(ask, json=body)
    assert r.status_code == 403 and r.json()["error"]["code"] == "pro_required"
    await _pro()
    r = await client.post(ask, json=body)
    assert r.status_code == 200 and "event: done" in r.text
