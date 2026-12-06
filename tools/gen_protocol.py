"""Protokol üretimi (K14): pydantic modellerinden JSON Schema ve TS türleri.

Kullanım: python tools/gen_protocol.py          dosyaları yazar
          python tools/gen_protocol.py --check  depodakiler güncel değilse 1 döner
"""

import json
import re
import sys
from pathlib import Path
from typing import Any, get_args

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "daemon" / "src"))

from pydantic import TypeAdapter  # noqa: E402
from pydantic.json_schema import models_json_schema  # noqa: E402

from masa_daemon import protocol as p  # noqa: E402

TS_PATH = "ui/src/lib/protocol.gen.ts"
IDENT = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")


def _dump(obj: Any) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False) + "\n"


def _ref(model: type) -> dict[str, str]:
    return {"$ref": f"#/$defs/{model.__name__}"}


def _all_defs() -> dict[str, Any]:
    models = [
        *p.REQUESTS, *p.EVENT_MODELS, p.OkResponse, p.ErrorResponse, p.Health,
        p.AttachFrame, p.ResizeFrame, p.ExitFrame, p.ResyncFrame, p.ErrorFrame,
        *(r for _, r in p.COMMANDS.values()), p.AgentEvent,
    ]
    _, schema = models_json_schema([(m, "validation") for m in models])
    return dict(sorted(schema["$defs"].items()))


def schemas() -> dict[str, str]:
    out = {
        "request": TypeAdapter(p.ControlRequest).json_schema(),
        "response": TypeAdapter(p.ControlResponse).json_schema(),
        "event": TypeAdapter(p.ControlEvent).json_schema(),
        "term_client_frame": TypeAdapter(p.TermClientFrame).json_schema(),
        "term_server_frame": TypeAdapter(p.TermServerFrame).json_schema(),
        "health": p.Health.model_json_schema(),
        "commands": {
            "protocol_version": p.PROTOCOL_VERSION,
            "commands": {c: {"params": _ref(a), "result": _ref(b)} for c, (a, b) in p.COMMANDS.items()},
            "events": {e: _ref(d) for e, d in p.EVENTS.items()},
            "$defs": _all_defs(),
        },
    }
    return {f"protocol/schema/{k}.json": _dump(v) for k, v in out.items()}


def ts_type(s: dict[str, Any]) -> str:
    if "$ref" in s:
        return s["$ref"].rsplit("/", 1)[1]
    if "const" in s:
        return json.dumps(s["const"], ensure_ascii=False)
    if "enum" in s:
        return " | ".join(json.dumps(x, ensure_ascii=False) for x in s["enum"])
    for key in ("anyOf", "oneOf"):
        if key in s:
            return " | ".join(ts_type(x) for x in s[key])
    t = s.get("type")
    if t == "string":
        return "string"
    if t in ("integer", "number"):
        return "number"
    if t == "boolean":
        return "boolean"
    if t == "null":
        return "null"
    if t == "array":
        item = ts_type(s.get("items", {}))
        return f"({item})[]" if " " in item else f"{item}[]"
    if t == "object":
        props = s.get("properties")
        if props:
            return _ts_object(s)
        extra = s.get("additionalProperties")
        if isinstance(extra, dict):
            return f"Record<string, {ts_type(extra)}>"
        return "Record<string, never>"
    if not s:
        return "unknown"
    raise ValueError(f"desteklenmeyen şema: {s}")


def _ts_object(s: dict[str, Any], indent: str = "") -> str:
    required = set(s.get("required", []))
    lines = ["{"]
    for name, sub in s["properties"].items():
        key = name if IDENT.match(name) else json.dumps(name)
        opt = "" if name in required else "?"
        lines.append(f"{indent}  {key}{opt}: {ts_type(sub)};")
    lines.append(indent + "}")
    return "\n".join(lines)


def _literal_union(name: str, alias: Any) -> str:
    vals = ", ".join(json.dumps(v) for v in get_args(alias))
    const = re.sub(r"(?<!^)([A-Z])", r"_\1", name).upper() + ("ES" if name.endswith("s") else "S")
    return f"export const {const} = [{vals}] as const;\nexport type {name} = (typeof {const})[number];\n"


def typescript() -> str:
    out = ["// Üretildi: tools/gen_protocol.py (kaynak: daemon/src/masa_daemon/protocol.py). Elle düzenleme.\n"]
    out.append(f"export const PROTOCOL_VERSION = {p.PROTOCOL_VERSION};\n")
    for name in ("ErrorCode", "AgentState", "AgentEventKind", "Provider", "EventSource",
                 "Confidence", "AttentionState", "NoteStatus", "NoteKind", "NoteSource", "NoteMediaKind"):
        out.append(_literal_union(name, getattr(p, name)))
    for name, s in _all_defs().items():
        if s.get("type") == "object" and s.get("properties"):
            out.append(f"export interface {name} {_ts_object(s)}\n")
        else:
            out.append(f"export type {name} = {ts_type(s)};\n")

    def union(name: str, models: list[type]) -> str:
        return f"export type {name} =\n" + "".join(f"  | {m.__name__}\n" for m in models)[:-1] + ";\n"

    out.append(union("ControlRequest", p.REQUESTS))
    out.append(union("ControlResponse", [p.OkResponse, p.ErrorResponse]))
    out.append(union("ControlEvent", p.EVENT_MODELS))
    out.append(union("TermClientFrame", [p.AttachFrame, p.ResizeFrame]))
    out.append(union("TermServerFrame", [p.ExitFrame, p.ResyncFrame, p.ErrorFrame]))
    cmds = "".join(f'  "{c}": {{ params: {a.__name__}; result: {b.__name__} }};\n'
                   for c, (a, b) in p.COMMANDS.items())
    out.append(f"export interface Commands {{\n{cmds}}}\n")
    evs = "".join(f'  "{e}": {d.__name__};\n' for e, d in p.EVENTS.items())
    out.append(f"export interface Events {{\n{evs}}}\n")
    return "\n".join(out)


def generate() -> dict[str, str]:
    files = schemas()
    files[TS_PATH] = typescript()
    return files


def main(argv: list[str]) -> int:
    files = generate()
    if "--check" in argv:
        stale = [rel for rel, text in files.items()
                 if not (ROOT / rel).exists()
                 or (ROOT / rel).read_text(encoding="utf-8").replace("\r\n", "\n") != text]
        for rel in stale:
            print(f"güncel değil: {rel}")
        return 1 if stale else 0
    for rel, text in files.items():
        path = ROOT / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
