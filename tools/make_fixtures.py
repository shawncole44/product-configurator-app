"""Generate random configurations with the reference Python engine, for the TypeScript equivalence test.

Usage: python3 -I tools/make_fixtures.py <workbook folder> <out.json> [walks per product]

Each fixture holds the product, region, unit quantity, the answers given at each question, and the
quote lines and total the reference engine produced. tests/equivalence.test.ts replays the answers
through the TypeScript engine and requires identical output.
"""
from __future__ import annotations

import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import reference_engine as ref  # noqa: E402


def random_entries(rng: random.Random, q: dict) -> list[list]:
    opts = q["choices"]
    one = q["selection_rule"].startswith("choose exactly one")
    if one:
        return [[rng.choice(opts)["id"], None]]
    picks = [o for o in opts if rng.random() < 0.35 and o["description"].casefold() != "none"]
    out = []
    for o in picks:
        inp = o["input"]
        if inp.startswith("quantity"):
            out.append([o["id"], rng.randint(0, 3)])
        elif inp == "text":
            out.append([o["id"], f"T{rng.randint(100, 999)}"])
        elif inp.startswith("date"):
            out.append([o["id"], f"2026-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"])
        else:
            out.append([o["id"], None])
    if not out and rng.random() < 0.3:
        nones = [o for o in opts if o["description"].casefold() == "none"]
        if nones:
            out = [[nones[-1]["id"], None]]
    return out


def walk(rng: random.Random, model: "ref.ProductModel") -> dict:
    reg = rng.choice(model.regions)
    unit_qty = rng.randint(1, 3)
    answers: list[list] = []
    for _ in range(500):
        res = ref.evaluate(model, reg, answers)
        if res.complete:
            break
        answers.append([res.question["question_id"], random_entries(rng, res.question)])
    res = ref.evaluate(model, reg, answers)
    assert res.complete, "walk did not complete"
    lines = ref.build_lines(res.selections, reg, unit_qty, 1)
    keep = ("code", "description", "list_price", "quantity", "extended", "on_proforma", "question")
    return {
        "product": model.product, "region": reg.index, "unitQty": unit_qty, "answers": answers,
        "auto": [a["question_id"] for a in res.auto],
        "lines": [{k: ln.get(k) for k in keep} for ln in lines],
        "total": sum(ln["extended"] for ln in lines),
    }


def main(src: str, out: str, n: int) -> int:
    rng = random.Random(20261204)
    fixtures = []
    for name, path in ref.find_products(src).items():
        model = ref.compile_workbook(path)
        for _ in range(n):
            fixtures.append(walk(rng, model))
    with open(out, "w", encoding="utf-8") as f:
        json.dump(fixtures, f, ensure_ascii=False, separators=(",", ":"))
    print(f"{len(fixtures)} fixtures written to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 500))
