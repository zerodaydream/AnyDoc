"""Link doc nodes to the code they name in the graphify graph.

Scans each extracted doc for repo paths, dotted modules and `symbols` that match one code node,
then writes `references` edges into the semantic cache (survives rebuilds) and graph.json.
Re-run after any semantic re-extraction: python .claude/graphify_bridge.py
"""

import json
import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "graphify-out"
MARK = "doc_mention"
PATH_RE = re.compile(r"\b((?:backend|frontend|eval|scripts|migrations)/[\w./-]+\.(?:py|tsx?|mjs|json))\b")
MODULE_RE = re.compile(r"\b(backend(?:\.\w+)+)\b")
TICK_RE = re.compile(r"`([^`\n]+)`")
IDENT_RE = re.compile(r"^[A-Za-z_][\w]*(?:\.[A-Za-z_]\w*)?(?:\(\))?$")


def stem_id(path: str) -> str:
    """Graphify file-node id for a repo-relative path."""
    return re.sub(r"[^0-9a-z]+", "_", re.sub(r"\.\w+$", "", path).lower()).strip("_")


def anchor(token: str, doc_nodes: list[dict], default: str) -> str:
    """Most specific doc node whose label names the token, else the doc's file node."""
    if len(token) < 4:
        return default
    hits = [n for n in doc_nodes if token in n["label"]]
    return min(hits, key=lambda n: len(n["label"]))["id"] if hits else default


def main() -> None:
    graph = json.loads((OUT / "graph.json").read_text())
    nodes = {n["id"]: n for n in graph["nodes"]}
    code = {i: n for i, n in nodes.items() if n.get("_origin") == "ast"}

    symbols: dict[str, set[str]] = defaultdict(set)
    for i, n in code.items():
        src = str(n.get("source_file", ""))
        if "/tests/" in src or ".test." in src or src.endswith(".json"):
            continue
        name = n["label"].lstrip(".").removesuffix("()")
        if len(name) >= 4 and re.fullmatch(r"[A-Za-z_]\w*", name):
            symbols[name].add(i)
    unique = {k: next(iter(v)) for k, v in symbols.items() if len(v) == 1}

    def resolve(token: str) -> str | None:
        token = token.strip().removesuffix("()")
        if "/" in token:
            nid = stem_id(token)
            return nid if nid in code else None
        if token.startswith("backend."):
            nid = stem_id(token.replace(".", "/") + ".py")
            return nid if nid in code else None
        if not IDENT_RE.match(token):
            return None
        head, _, tail = token.partition(".")
        return unique.get(tail) or unique.get(head)

    caches = [p for p in (OUT / "cache" / "semantic").rglob("*.json")]
    new_links: list[dict] = []
    for cpath in caches:
        entry = json.loads(cpath.read_text())
        doc_nodes = entry.get("nodes", [])
        if not doc_nodes:
            continue
        src = doc_nodes[0]["source_file"]
        doc_path = ROOT / src
        if not doc_path.is_file():
            continue
        file_id = stem_id(src)
        anchor_default = file_id if any(n["id"] == file_id for n in doc_nodes) else doc_nodes[0]["id"]

        edges: dict[tuple[str, str], dict] = {}
        for lineno, line in enumerate(doc_path.read_text(errors="replace").splitlines(), 1):
            tokens = set(PATH_RE.findall(line)) | set(MODULE_RE.findall(line))
            tokens |= {t for t in TICK_RE.findall(line) if IDENT_RE.match(t) or "/" in t}
            for tok in tokens:
                target = resolve(tok)
                if not target:
                    continue
                key = tok.removesuffix("()").rstrip("/").split("/")[-1]
                source = anchor(key, doc_nodes, anchor_default)
                edges.setdefault(
                    (source, target),
                    {
                        "source": source,
                        "target": target,
                        "relation": "references",
                        "confidence": "EXTRACTED",
                        "confidence_score": 1.0,
                        "context": MARK,
                        "source_file": src,
                        "source_location": f"L{lineno}",
                        "weight": 1.0,
                        "_origin": "semantic",
                    },
                )

        entry["edges"] = [e for e in entry.get("edges", []) if e.get("context") != MARK] + list(edges.values())
        cpath.write_text(json.dumps(entry, ensure_ascii=False))
        new_links += edges.values()

    graph["links"] = [e for e in graph["links"] if e.get("context") != MARK] + new_links
    (OUT / "graph.json").write_text(json.dumps(graph, ensure_ascii=False))
    print(f"{len(new_links)} doc->code edges across {len({e['source_file'] for e in new_links})} docs")


if __name__ == "__main__":
    main()
