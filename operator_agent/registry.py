"""The registries: owner, products, agents, tools. Files in registry/ are the source of truth.

Every entry is checked against its schema when it is loaded. An entry that fails is never given to an
agent. A child agent inherits from its parent; it can make a tool stricter, never looser.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from jsonschema import Draft202012Validator

from .store import REPO

STRICT = {"act": 0, "act_and_tell": 1, "wait": 2, "never": 3}


class BadEntry(Exception):
    pass


def _read(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


def check(entry: dict, schema: dict, name: str) -> None:
    errs = sorted(Draft202012Validator(schema).iter_errors(entry), key=lambda e: list(map(str, e.path)))
    if errs:
        raise BadEntry(f"{name}: " + "; ".join(f"{'/'.join(map(str, e.path)) or 'entry'}: {e.message[:160]}" for e in errs[:4]))


class Registry:
    def __init__(self, root: Path | None = None) -> None:
        self.root = root or REPO / "registry"
        self.rejected: dict[str, str] = {}
        self.schemas = {k: _read(self.root / "schemas" / f"{k}.schema.json") for k in ("agent", "product", "owner")}
        self.tools = _read(self.root / "tools.json")
        self.owners = self._load("owners", "owner")
        self.products = self._load("products", "product")
        self.agents = self._agents()

    def _load(self, folder: str, kind: str) -> dict[str, dict]:
        out = {}
        for p in sorted((self.root / folder).glob("*.json")):
            try:
                e = _read(p)
                check(e, self.schemas[kind], p.name)
                out[e["id"]] = e
            except (BadEntry, ValueError) as x:
                self.rejected[f"{folder}/{p.name}"] = str(x)
        return out

    def _agents(self) -> dict[str, dict]:
        raw = {p.stem: _read(p) for p in sorted((self.root / "agents").glob("*.json"))}
        out = {}
        for name in raw:
            try:
                e = self._inherit(name, raw)
                check(e, self.schemas["agent"], name)
                unknown = [t for t in e["tools"] if t not in self.tools]
                if unknown:
                    raise BadEntry(f"{name}: unknown tools {unknown}")
                if not e.get("abstract"):
                    out[name] = e
            except BadEntry as x:
                self.rejected[f"agents/{name}.json"] = str(x)
        return out

    def _inherit(self, name: str, raw: dict[str, dict], seen: tuple = ()) -> dict:
        if name not in raw or name in seen:
            raise BadEntry(f"{name}: parent missing or a circle")
        me = copy.deepcopy(raw[name])
        if not me.get("extends"):
            return me
        dad = self._inherit(me["extends"], raw, (*seen, name))
        for tool, tier in me.get("tools", {}).items():
            if tool in dad["tools"] and STRICT.get(tier, 9) < STRICT[dad["tools"][tool]]:
                raise BadEntry(f"{name}: {tool} cannot be looser than in {me['extends']}")
        out = {**dad, **me, "tools": {**dad["tools"], **me.get("tools", {})}}
        for f in ("instructions", "keep_out", "evals"):  # these always add to the parent's
            mine = [x for x in me.get(f, []) if x != "+"]
            out[f] = dad[f] + [x for x in mine if x not in dad[f]]
        out["abstract"] = me.get("abstract", False)
        return out

    def by_trigger(self, kind: str) -> str | None:
        for name, a in self.agents.items():
            if kind in a["triggers"]:
                return name
        return None
