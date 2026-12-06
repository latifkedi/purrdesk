"""Sözleşme testi (P1): fixture'lar modellerle uyumlu, üretilen dosyalar güncel."""

import json
import sys
from pathlib import Path

import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError

from masa_daemon import protocol as p

ROOT = Path(__file__).resolve().parents[2]
FX = ROOT / "protocol" / "fixtures"
sys.path.insert(0, str(ROOT / "tools"))
import gen_protocol  # noqa: E402

REQ = TypeAdapter(p.ControlRequest)
EVT = TypeAdapter(p.ControlEvent)
RESP = TypeAdapter(p.ControlResponse)
TERM = {"term_client": TypeAdapter(p.TermClientFrame), "term_server": TypeAdapter(p.TermServerFrame)}

VALID = sorted((FX / "valid").glob("*.json"))
INVALID = sorted((FX / "invalid").glob("*.json"))


def _load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _validate(name: str, msg) -> None:
    kind, _, rest = name.partition(".")
    if kind == "request":
        parsed = REQ.validate_python(msg)
        assert rest == f"{parsed.cmd}.json" or rest.startswith(f"{parsed.cmd}.")
    elif kind == "response":
        resp = RESP.validate_python(msg)
        cmd = rest.removesuffix(".json")
        if cmd in p.COMMANDS:
            assert resp.ok
            p.parse_result(cmd, resp.data)
    elif kind == "result":
        p.parse_result(msg["cmd"], msg["data"])
    elif kind == "event":
        assert EVT.validate_python(msg).event + ".json" == rest
    elif kind in TERM:
        TERM[kind].validate_python(msg)
    elif kind == "health":
        p.Health.model_validate(msg)
    elif kind == "agent_event":
        p.AgentEvent.model_validate(msg)
    else:
        raise AssertionError(f"bilinmeyen fixture türü: {name}")


@pytest.mark.parametrize("path", VALID, ids=lambda x: x.name)
def test_gecerli_fixture_gecer(path: Path) -> None:
    _validate(path.name, _load(path))


@pytest.mark.parametrize("path", INVALID, ids=lambda x: x.name)
def test_gecersiz_fixture_reddedilir(path: Path) -> None:
    case = _load(path)
    with pytest.raises(ValidationError) as exc:
        _validate(path.name, case["message"])
    types = {e["type"] for e in exc.value.errors()}
    assert case["expect"] in types, types


def test_her_komut_olay_ve_cerceve_icin_fixture_var() -> None:
    names = {x.name for x in VALID}
    bad = {x.name for x in INVALID}
    for cmd in p.COMMANDS:
        assert f"request.{cmd}.json" in names and f"response.{cmd}.json" in names
        assert f"request.{cmd}.json" in bad
    for ev in p.EVENTS:
        assert f"event.{ev}.json" in names and f"event.{ev}.json" in bad
    for frame in ("term_client.attach", "term_client.resize", "term_server.exit",
                  "term_server.resync", "term_server.error"):
        assert f"{frame}.json" in names and f"{frame}.json" in bad


def test_bilinmeyen_alan_her_modelde_reddedilir() -> None:
    models = {x for x in vars(p).values() if isinstance(x, type) and issubclass(x, BaseModel) and x is not BaseModel}
    models |= {*p.REQUESTS, *p.EVENT_MODELS}
    assert len(models) > 50
    for model in models:
        assert model.model_config.get("extra") == "forbid", model.__name__
        assert model.model_config.get("strict") is True, model.__name__
    msg = _load(FX / "valid" / "request.terminal.open.json")
    msg["data"]["cwd"] = "C:\\"
    with pytest.raises(ValidationError) as exc:
        REQ.validate_python(msg)
    assert exc.value.errors()[0]["type"] == "extra_forbidden"


def test_hello_surum_uyusmazligi_ayristirilir() -> None:
    msg = _load(FX / "valid" / "request.hello.version_mismatch.json")
    parsed = REQ.validate_python(msg)
    assert parsed.data.protocol_version != p.PROTOCOL_VERSION


def test_snapshot_fixture_gercekci() -> None:
    snap = p.parse_result("snapshot", _load(FX / "valid" / "response.snapshot.json")["data"])
    assert (len(snap.projects), len(snap.terminals), len(snap.agents), len(snap.tasks)) == (6, 4, 3, 3)
    assert len({a.state for a in snap.agents}) == 3


def test_uretilen_dosyalar_guncel() -> None:
    files = gen_protocol.generate()
    assert gen_protocol.TS_PATH in files
    for rel, text in files.items():
        disk = (ROOT / rel).read_text(encoding="utf-8").replace("\r\n", "\n")
        assert disk == text, f"güncel değil: {rel} (python tools/gen_protocol.py)"


def test_ts_donusturucu() -> None:
    assert gen_protocol.ts_type({"anyOf": [{"type": "string"}, {"type": "null"}]}) == "string | null"
    assert gen_protocol.ts_type({"type": "array", "items": {"enum": ["a", "b"]}}) == '("a" | "b")[]'
    assert gen_protocol.ts_type({"type": "object", "additionalProperties": {"type": "integer"}}) == \
        "Record<string, number>"
    assert gen_protocol.ts_type({"type": "object", "properties": {}}) == "Record<string, never>"
    assert gen_protocol.ts_type({"$ref": "#/$defs/Terminal"}) == "Terminal"
    assert gen_protocol.ts_type({}) == "unknown"
    obj = gen_protocol.ts_type({"type": "object", "properties": {"a": {"const": 1}, "b-c": {"type": "boolean"}},
                                "required": ["a"]})
    assert obj == '{\n  a: 1;\n  "b-c"?: boolean;\n}'
    with pytest.raises(ValueError):
        gen_protocol.ts_type({"type": "tuple"})


def test_yanit_ayirici_anahtarlari_gecerli_json() -> None:
    # Python bool anahtarları "True"/"False" değil, JSON "true"/"false" olarak serileştirilmeli.
    text = gen_protocol.generate()["protocol/schema/response.json"]
    mapping = json.loads(text)["discriminator"]["mapping"]
    assert set(mapping) == {"true", "false"}
    assert "True" not in text and "False" not in text


def test_uretim_kaynak_agaca_yazmaz() -> None:
    before = {rel: (ROOT / rel).read_bytes() for rel in gen_protocol.generate()}
    gen_protocol.generate()
    assert before == {rel: (ROOT / rel).read_bytes() for rel in before}
