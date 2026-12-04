"""Convert '<PRODUCT>-Product Configurator.xls' workbooks into JSON rule files for the web app.

Usage: python3 -I tools/import_workbooks.py <workbook folder> <output folder>

Compilation uses the reference Python engine (tools/reference_engine.py, the port of Engine.xls),
so the web app sees exactly the rules, prices and validation messages the original engine produces.
Writes one <PRODUCT>.json per workbook plus index.json listing the products.
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import reference_engine as ref  # noqa: E402


def model_to_json(m: "ref.ProductModel", grid_name: str) -> dict:
    return {
        "product": m.product,
        "sourceFile": os.path.basename(m.path),
        "managerName": grid_name,
        "effectiveStart": m.effective_start.date().isoformat() if m.effective_start else None,
        "effectiveEnd": m.effective_end.date().isoformat() if m.effective_end else None,
        "regions": [{"index": r.index, "name": r.name, "currency": r.currency} for r in m.regions],
        "errors": m.errors,
        "warnings": [w for w in m.warnings if "expired" not in w and "not effective" not in w],
        "regionErrors": {str(k): v for k, v in m.region_errors.items()},
        "characteristics": [
            {
                "id": ch.id, "sapCode": ch.sap_code, "row": ch.row, "type": ch.type, "print": ch.print,
                "question": ch.question, "tip": ch.tip,
                "choices": [
                    {
                        "id": c.id, "sapCode": c.sap_code, "row": c.row, "type": c.type, "print": c.print,
                        "description": c.description, "tip": c.tip, "sapDescription": c.sap_description,
                        "askIf": c.ask_if, "askIfRaw": c.ask_if_raw, "and": c.and_condition, "not": c.not_condition,
                        "prices": c.prices, "priceNa": c.price_na, "priceBlank": c.price_blank,
                        "descFile": c.desc_file, "noteFile": c.note_file,
                    }
                    for c in ch.choices
                ],
            }
            for ch in m.characteristics
        ],
    }


def main(src: str, out: str) -> int:
    os.makedirs(out, exist_ok=True)
    products = ref.find_products(src)
    index = []
    for name, path in products.items():
        m = ref.compile_workbook(path)
        g = ref.Grid(path)
        data = model_to_json(m, g.text(1, 2).strip())
        with open(os.path.join(out, f"{name}.json"), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        n_choices = sum(len(c["choices"]) for c in data["characteristics"])
        index.append({
            "product": name, "file": f"{name}.json", "questions": len(data["characteristics"]),
            "choices": n_choices, "effectiveStart": data["effectiveStart"], "effectiveEnd": data["effectiveEnd"],
            "regions": [r["name"] for r in data["regions"]],
        })
        print(f"{name}: {len(data['characteristics'])} questions, {n_choices} choices, "
              f"{len(m.errors)} errors, {len(m.warnings)} warnings")
    with open(os.path.join(out, "index.json"), "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
