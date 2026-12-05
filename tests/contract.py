"""Validate a wrapped.json document against contract.json.

The contract is data, so the checker is a small interpreter over it rather than a
second description of the shape written in Python. Types: int, float, number,
string, bool. A dict means an object, a one-element list means "list of", and a
key ending in `?` is optional.
"""
import json
from pathlib import Path

CONTRACT = Path(__file__).resolve().parent.parent / "contract.json"


def load() -> dict:
    return json.loads(CONTRACT.read_text())


def _type_ok(value, kind: str) -> bool:
    if kind == "int":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "float":
        return isinstance(value, float)
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if kind == "string":
        return isinstance(value, str)
    if kind == "bool":
        return isinstance(value, bool)
    return False


def validate(doc, spec=None, path="") -> list[str]:
    """Return a list of human-readable problems; empty means valid."""
    if spec is None:
        spec = load()["fields"]
    problems: list[str] = []

    if doc is None:
        problems.append(f"{path or '<root>'}: null is never allowed; omit the key instead")
        return problems

    if isinstance(spec, str):
        if not _type_ok(doc, spec):
            problems.append(f"{path or '<root>'}: expected {spec}, got {type(doc).__name__}")
        return problems

    if isinstance(spec, list):
        if not isinstance(doc, list):
            problems.append(f"{path}: expected list, got {type(doc).__name__}")
            return problems
        template = spec[0] if spec else None
        for i, item in enumerate(doc):
            problems += validate(item, template, f"{path}[{i}]")
        return problems

    if isinstance(spec, dict):
        if not isinstance(doc, dict):
            problems.append(f"{path or '<root>'}: expected object, got {type(doc).__name__}")
            return problems
        for key, sub in spec.items():
            optional = key.endswith("?")
            name = key[:-1] if optional else key
            if name not in doc:
                if not optional:
                    problems.append(f"{path}.{name}: missing")
                continue
            problems += validate(doc[name], sub, f"{path}.{name}" if path else name)
        extra = set(doc) - {k.rstrip("?") for k in spec}
        for name in sorted(extra):
            problems.append(f"{path}.{name}: not in the contract")
        return problems

    problems.append(f"{path}: invalid contract node {spec!r}")
    return problems
