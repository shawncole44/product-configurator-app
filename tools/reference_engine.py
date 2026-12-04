"""
title: Product Configurator
author: Python port of Engine.xls (VBA by Shawn Cole and Ron Gordon, 2004)
version: 1.0.0
requirements: xlrd, openpyxl
description: Rule-based product configurator. Reads "<PRODUCT>-Product Configurator.xls" dependency
    workbooks (the same files Engine.xls uses), asks the configuration questions in order, applies the
    Ask If rules exactly as the VBA engine does, and builds a priced quote with SAP codes.

This single file is three things:
  1. The configurator engine (a faithful port of Engine.xls: Compile, RunEngine, ReadyToShow, output).
  2. An Open WebUI Tool (class Tools) so a local model can drive configurations in chat.
  3. A command-line tester:
        python product_configurator.py validate <folder-or-file>   check workbooks for errors
        python product_configurator.py tree <file>                 print the question/rule structure
        python product_configurator.py run <folder>                walk through a configuration in the terminal

The Excel dependency workbooks remain the source of truth. Edits are picked up automatically
(each workbook is re-read when its modification time changes).
"""

from __future__ import annotations

import datetime as _dt
import glob
import json
import os
import re
import sys
from dataclasses import dataclass, field
from typing import Any, Optional

try:
    from pydantic import BaseModel, Field
except ImportError:  # CLI use without pydantic installed
    BaseModel = object  # type: ignore

    def Field(default=None, **_kw):  # type: ignore
        return default


# ---------------------------------------------------------------------------
# Sheet layout constants (identical to Engine.xls)
# ---------------------------------------------------------------------------
SHEET_NAME = "Configurator"
COL_ID, COL_TYPE, COL_ASK_IF, COL_SAP_DESC, COL_DESC = 1, 2, 3, 4, 5
COL_DESC_FILE, COL_NOTE_FILE = 14, 15
STARTING_ROW = 6
PRICE_ROW, PRICE_COL = 5, 6          # region names on row 5 from column F; currency header on row 4
PRODUCT_FILE_RE = re.compile(r"^(?!~\$)(.+?)-Product[ _]Configurator\.xls[xm]?$", re.IGNORECASE)

CHOOSE_ONE, CHOOSE_ANY = "Choose One", "Choose Any"
T_CHOICE, T_NUMBER, T_DATE, T_TEXT = "Choice", "Number", "Date", "Text"


class ConfiguratorError(Exception):
    pass


# ---------------------------------------------------------------------------
# Excel reading (.xls via xlrd, .xlsx/.xlsm via openpyxl cached values)
# ---------------------------------------------------------------------------
class Grid:
    """1-based cell access returning (displayed text, raw value)."""

    def __init__(self, path: str, sheet: str = SHEET_NAME):
        self.path = path
        self.cells: dict[tuple[int, int], tuple[str, Any]] = {}
        self.nrows = 0
        ext = os.path.splitext(path)[1].lower()
        if ext == ".xls":
            import xlrd

            book = xlrd.open_workbook(path)
            try:
                ws = book.sheet_by_name(sheet)
            except xlrd.XLRDError:
                raise ConfiguratorError(f"{os.path.basename(path)} has no '{sheet}' sheet")
            self.nrows = ws.nrows
            for r in range(ws.nrows):
                for c in range(ws.ncols):
                    cell = ws.cell(r, c)
                    if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                        continue
                    if cell.ctype == xlrd.XL_CELL_DATE:
                        val = xlrd.xldate_as_datetime(cell.value, book.datemode)
                    elif cell.ctype == xlrd.XL_CELL_ERROR:
                        val = "#ERROR"
                    elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                        val = bool(cell.value)
                    else:
                        val = cell.value
                    self.cells[(r + 1, c + 1)] = (self._to_text(val), val)
        else:
            import openpyxl

            book = openpyxl.load_workbook(path, data_only=True, read_only=True)
            if sheet not in book.sheetnames:
                raise ConfiguratorError(f"{os.path.basename(path)} has no '{sheet}' sheet")
            ws = book[sheet]
            for r, row in enumerate(ws.iter_rows(values_only=True), start=1):
                self.nrows = r
                for c, val in enumerate(row, start=1):
                    if val is None or val == "":
                        continue
                    self.cells[(r, c)] = (self._to_text(val), val)
            book.close()

    @staticmethod
    def _to_text(val: Any) -> str:
        if isinstance(val, float) and val.is_integer():
            return str(int(val))
        if isinstance(val, _dt.datetime):
            return val.date().isoformat() if val.time() == _dt.time() else val.isoformat()
        return str(val)

    def text(self, r: int, c: int) -> str:
        return self.cells.get((r, c), ("", None))[0]

    def value(self, r: int, c: int) -> Any:
        return self.cells.get((r, c), ("", None))[1]


# ---------------------------------------------------------------------------
# Data model (CCharacteristic / CChoice)
# ---------------------------------------------------------------------------
@dataclass
class Choice:
    id: str
    sap_code: str
    row: int
    type: str
    print: bool
    description: str
    tip: str
    sap_description: str
    ask_if: list[str]                 # referenced IDs (casefolded keys)
    ask_if_raw: str
    and_condition: bool
    not_condition: bool
    prices: list[float]               # per region: >0 price, 0 none/INFO, -1 RFQ
    price_na: list[bool]              # per region: cell said "N/A"
    price_blank: list[bool] = field(default_factory=list)   # per region: cell was empty
    desc_file: str = ""
    note_file: str = ""

    @property
    def key(self) -> str:
        return self.id.casefold()

    def missing_price(self, i: int) -> bool:
        """True when this region has no price (blank or N/A) but another region prices the item."""
        blank = self.price_blank[i] if self.price_blank else False
        return (blank or self.price_na[i]) and any(p > 0 for p in self.prices)

    @property
    def is_none(self) -> bool:
        return self.description.casefold() == "none"


@dataclass
class Characteristic:
    id: str
    sap_code: str
    row: int
    type: str                         # Choose One / Choose Any
    print: bool
    question: str
    tip: str
    choices: list[Choice] = field(default_factory=list)

    @property
    def key(self) -> str:
        return self.id.casefold()


@dataclass
class Region:
    index: int
    name: str
    currency: str
    column: int


@dataclass
class ProductModel:
    product: str
    path: str
    manager_email: str
    effective_start: Optional[_dt.datetime]
    effective_end: Optional[_dt.datetime]
    regions: list[Region]
    characteristics: list[Characteristic]
    errors: list[str]
    warnings: list[str]
    region_errors: dict[int, list[str]]
    by_key: dict[str, Any]            # casefolded id -> Characteristic | Choice

    def region(self, ref: Any) -> Region:
        if ref is None or ref == "":
            return self.regions[0]
        if isinstance(ref, int) or (isinstance(ref, str) and ref.strip().isdigit()):
            i = int(ref)
            if 0 <= i < len(self.regions):
                return self.regions[i]
        s = str(ref).strip().casefold()
        for r in self.regions:
            if r.name.casefold() == s:
                return r
        tests = (
            lambda n: n.startswith(s),
            lambda n: s in re.split(r"[^0-9a-z€£$¥]+", n),
            lambda n: s in n,
        )
        for test in tests:
            matches = [r for r in self.regions if test(r.name.casefold())]
            if len(matches) == 1:
                return matches[0]
        raise ConfiguratorError(
            f"Unknown region '{ref}'. Available: " + "; ".join(r.name for r in self.regions)
        )


# ---------------------------------------------------------------------------
# Parsing helpers (ParseID, ParseSAPCode, ParseDescription, ParseTipText)
# ---------------------------------------------------------------------------
def _strip_parens(s: str) -> str:
    if s.startswith("("):
        s = s[1:]
    if s.endswith(")"):
        s = s[:-1]
    return s


def parse_id(s: str) -> str:
    s = _strip_parens(s)
    i = s.rfind("/")
    return s.strip() if i < 0 else s[i + 1:].strip()


def parse_sap_code(s: str) -> str:
    s = _strip_parens(s)
    if re.search(r"\.[0-9]$", s):
        s = s[:-2]
    return s.replace("  /  ", " / ").strip()


def parse_description(s: str) -> str:
    i = s.find("{")
    return (s[:i] if i >= 0 else s).strip()


def parse_tip(s: str) -> str:
    i = s.find("{")
    if i < 0:
        return ""
    t = s[i + 1:]
    j = t.rfind("}")
    return (t[:j] if j >= 0 else t).strip()


# ---------------------------------------------------------------------------
# Compile (port of Engine.Compile + frmChoosePrice region discovery)
# ---------------------------------------------------------------------------
def compile_workbook(path: str) -> ProductModel:
    g = Grid(path)
    fname = os.path.basename(path)
    m = PRODUCT_FILE_RE.match(fname)
    product = m.group(1) if m else os.path.splitext(fname)[0]
    errors: list[str] = []
    warnings: list[str] = []
    region_errors: dict[int, list[str]] = {}

    # Regions and currencies (frmChoosePrice)
    regions: list[Region] = []
    c = PRICE_COL
    while g.text(PRICE_ROW, c).strip():
        header = g.text(PRICE_ROW - 1, c).strip()
        if " " not in header:
            errors.append(
                f"Cell {_cell(PRICE_ROW - 1, c)}: price heading must be the currency symbol, a space and 'Price'"
            )
            cur = header
        else:
            cur = header.split(" ", 1)[0]
        regions.append(Region(len(regions), g.text(PRICE_ROW, c).strip(), cur, c))
        c += 1
    if not regions:
        errors.append("There is no price information (no region names on row 5 from column F).")

    # Effective dates (Compile header checks)
    start, end = g.value(2, 2), g.value(2, 3)
    start = start if isinstance(start, _dt.datetime) else None
    end = end if isinstance(end, _dt.datetime) else None
    now = _dt.datetime.now()
    if start is None:
        warnings.append("No valid effective start date in cell B2.")
    if end is None:
        warnings.append("No valid effective end date in cell C2.")
    if start and end:
        months = (end.year - start.year) * 12 + end.month - start.month
        if months < 2:
            warnings.append("Effective start and end dates are less than 2 months apart.")
        if months > 13:
            warnings.append("Effective start and end dates are more than a year apart.")
    if start and now < start:
        warnings.append(f"This configurator is not effective until {start.date()}.")
    if end and end < now:
        warnings.append(f"This configurator expired on {end.date()}. Prices may be out of date.")

    by_key: dict[str, Any] = {}
    chars: list[Characteristic] = []

    def defined(key: str) -> bool:
        return key == "any" or key in by_key

    r = STARTING_ROW
    blanks = 0
    limit = g.nrows + 5
    while True:
        s = g.text(r, COL_ID).strip()
        if s == "":
            blanks += 1
        else:
            blanks = 0
            ch_print = True
            if s.startswith("("):
                ch_print = False
                if not s.endswith(")"):
                    errors.append(f"Row {r}: missing right parenthesis.")
            cid = parse_id(s)
            if defined(cid.casefold()):
                errors.append(f"Row {r}: characteristic ID '{cid}' is not unique.")
            ctype_raw = g.text(r, COL_TYPE).strip()
            ctype = {"choose one": CHOOSE_ONE, "choose any": CHOOSE_ANY}.get(ctype_raw.casefold())
            if ctype is None:
                errors.append(f"Row {r}: characteristic type must be 'Choose One' or 'Choose Any' (found '{ctype_raw}').")
                ctype = CHOOSE_ONE
            desc_raw = g.text(r, COL_DESC).strip()
            if not desc_raw:
                errors.append(f"Row {r}: missing the question text (column E).")
            tip = parse_tip(desc_raw) or (
                "Choose only one of the items listed below." if ctype == CHOOSE_ONE
                else "Choose zero, one, or several of the items listed below."
            )
            ch = Characteristic(cid, parse_sap_code(s), r, ctype, ch_print, parse_description(desc_raw), tip)
            sibling_keys: set[str] = set()

            r += 1
            s = g.text(r, COL_ID).strip()
            while s != "":
                ok_print = ch_print
                if ok_print and s.startswith("("):
                    ok_print = False
                    if not s.endswith(")"):
                        errors.append(f"Row {r}: missing right parenthesis.")
                choice_id = parse_id(s)
                k = choice_id.casefold()
                if defined(k):
                    errors.append(f"Row {r}: choice ID '{choice_id}' is not unique.")
                elif k in sibling_keys or k == ch.key:
                    warnings.append(f"Row {r}: choice ID '{choice_id}' repeats within '{cid}' (Engine.xls does not catch this).")
                sibling_keys.add(k)

                t_raw = g.text(r, COL_TYPE).strip()
                ttype = {"choice": T_CHOICE, "number": T_NUMBER, "date": T_DATE, "text": T_TEXT}.get(t_raw.casefold())
                if ttype is None:
                    errors.append(f"Row {r}: choice type must be Choice, Number, Text or Date (found '{t_raw}').")
                    ttype = T_CHOICE
                if ttype != T_CHOICE and ctype != CHOOSE_ANY:
                    errors.append(f"Row {r}: a {ttype} input may only be used inside a 'Choose Any' characteristic.")

                ask = g.text(r, COL_ASK_IF).strip() or "Any"
                ask_raw = ask
                neg = False
                if ask.casefold().startswith("not "):
                    neg, ask = True, ask[4:].strip()
                elif ask.startswith("~"):
                    neg, ask = True, ask[1:].strip()
                if "," in ask:
                    if "&" in ask:
                        errors.append(f"Row {r}: Ask If terms may be separated by comma or ampersand, but not both.")
                    terms, and_cond = ask.split(","), False
                else:
                    terms, and_cond = ask.split("&"), True
                refs = []
                for t in terms:
                    t = t.strip()
                    if not defined(t.casefold()):
                        errors.append(f"Row {r}: Ask If ID \"{t}\" has not been defined on an earlier row.")
                    refs.append(t.casefold())

                d_raw = g.text(r, COL_DESC).strip()
                if not d_raw:
                    errors.append(f"Row {r}: missing the description (column E).")
                description = parse_description(d_raw)
                if description.casefold() == "none" and g.text(r + 1, COL_ID).strip():
                    errors.append(f"Row {r}: 'None' must be the last choice.")

                prices, nas, pblank = [], [], []
                for reg in regions:
                    ptxt = g.text(r, reg.column).strip()
                    pval = g.value(r, reg.column)
                    na = False
                    if ptxt.upper() == "INFO" or ptxt == "":
                        p = 0.0
                    elif ptxt.upper() == "RFQ":
                        p = -1.0
                    elif ptxt.upper() in ("N/A", "NA", "#N/A"):
                        p, na = 0.0, True
                    elif isinstance(pval, (int, float)) and not isinstance(pval, bool):
                        p = float(pval)
                    else:
                        try:
                            p = float(ptxt.replace(",", ""))
                        except ValueError:
                            region_errors.setdefault(reg.index, []).append(
                                f"Row {r}: price '{ptxt}' in {reg.name} is not a number, INFO, RFQ or N/A.")
                            p = 0.0
                    if not ok_print and p != 0:
                        region_errors.setdefault(reg.index, []).append(
                            f"Row {r}: choice is marked ( ) as not printed on the Proforma but has a price in {reg.name}.")
                    prices.append(p)
                    nas.append(na)
                    pblank.append(ptxt == "")

                choice = Choice(
                    id=choice_id, sap_code=parse_sap_code(s), row=r, type=ttype, print=ok_print,
                    description=description, tip=parse_tip(d_raw),
                    sap_description=g.text(r, COL_SAP_DESC).strip(),
                    ask_if=refs, ask_if_raw=ask_raw, and_condition=and_cond, not_condition=neg,
                    prices=prices, price_na=nas, price_blank=pblank,
                    desc_file=g.text(r, COL_DESC_FILE).strip(), note_file=g.text(r, COL_NOTE_FILE).strip(),
                )
                ch.choices.append(choice)
                r += 1
                s = g.text(r, COL_ID).strip()

            # Engine.xls adds choices to the lookup only after the characteristic is complete
            by_key.setdefault(ch.key, ch)
            for chc in ch.choices:
                by_key.setdefault(chc.key, chc)
            chars.append(ch)
        r += 1
        if blanks >= 3 or r > limit:
            break

    if not chars:
        errors.append("No characteristics found starting at row 6.")
    return ProductModel(
        product=product, path=path, manager_email=g.text(1, 3).strip(),
        effective_start=start, effective_end=end, regions=regions, characteristics=chars,
        errors=errors, warnings=warnings, region_errors=region_errors, by_key=by_key,
    )


def _cell(r: int, c: int) -> str:
    return f"{chr(64 + c)}{r}"


_MODEL_CACHE: dict[str, tuple[float, ProductModel]] = {}


def load_model(path: str) -> ProductModel:
    mtime = os.path.getmtime(path)
    hit = _MODEL_CACHE.get(path)
    if hit and hit[0] == mtime:
        return hit[1]
    model = compile_workbook(path)
    _MODEL_CACHE[path] = (mtime, model)
    return model


def find_products(folder: str) -> dict[str, str]:
    """Map product name -> workbook path for every '<NAME>-Product Configurator.xls(x)' in folder."""
    out: dict[str, str] = {}
    for p in sorted(glob.glob(os.path.join(os.path.expanduser(folder), "*"))):
        m = PRODUCT_FILE_RE.match(os.path.basename(p))
        if m and os.path.isfile(p):
            out.setdefault(m.group(1), p)
    return out


# ---------------------------------------------------------------------------
# Engine (port of RunEngine / ReadyToAsk / ReadyToShow / frmProdConfig rules)
# ---------------------------------------------------------------------------
def ready_to_show(choice: Choice, selected: set[str]) -> bool:
    def is_sel(k: str) -> bool:
        return k == "any" or k in selected

    if not choice.not_condition:
        if choice.and_condition:
            return all(is_sel(k) for k in choice.ask_if)
        return any(is_sel(k) for k in choice.ask_if)
    if choice.and_condition:
        return any(not is_sel(k) for k in choice.ask_if)      # Not (A And B ...)
    return not any(is_sel(k) for k in choice.ask_if)          # Not (A Or B ...)


def format_money(v: float, currency: str) -> str:
    return f"{currency}{v:,.0f}"


def _price_label(c: Choice, reg: Region) -> Optional[str]:
    p = c.prices[reg.index]
    if p > 0:
        return format_money(p, reg.currency) + (" each" if c.type == T_NUMBER else "")
    if p < 0:
        return "RFQ (price on request)"
    return None


def _parse_date(v: Any) -> _dt.date:
    if isinstance(v, _dt.datetime):
        return v.date()
    if isinstance(v, _dt.date):
        return v
    s = str(v).strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d-%b-%Y", "%d %b %Y", "%B %d, %Y", "%b %d, %Y", "%m/%d/%y"):
        try:
            return _dt.datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    raise ValueError(f"'{v}' is not a date (use YYYY-MM-DD)")


class AnswerError(Exception):
    pass


def resolve_answer(ch: Characteristic, visible: list[Choice], entries: list[tuple[str, Any]],
                   all_choices: Optional[list[Choice]] = None) -> list[tuple[Choice, Any]]:
    """Validate an answer for one question. entries = [(choice ref, value or None), ...]."""
    all_choices = all_choices or ch.choices

    def find(ref: str, pool: list[Choice]) -> list[Choice]:
        k = ref.strip().casefold()
        for attr in ("key", "description", "sap_code", "sap_description"):
            hits = [c for c in pool if (getattr(c, attr) or "").casefold() == k] if attr != "key" else \
                [c for c in pool if c.key == k]
            if hits:
                return hits
        return []

    chosen: list[tuple[Choice, Any]] = []
    for ref, val in entries:
        if ref is None or str(ref).strip() == "":
            continue
        hits = find(str(ref), visible)
        if len(hits) > 1:
            raise AnswerError(f"'{ref}' is ambiguous; use one of the choice IDs: " +
                              ", ".join(h.id for h in hits))
        if not hits:
            if find(str(ref), all_choices):
                raise AnswerError(f"'{ref}' is not available for this configuration (its Ask If rule is not met).")
            raise AnswerError(f"'{ref}' is not a choice for '{ch.id}'. Valid choice IDs: " +
                              ", ".join(c.id for c in visible))
        c = hits[0]
        if any(c is x for x, _ in chosen):
            continue
        if c.type == T_NUMBER:
            if val is None or str(val).strip() == "":
                raise AnswerError(f"'{c.id}' needs a whole-number quantity, e.g. {c.id}=2")
            try:
                n = int(float(str(val).strip()))
            except ValueError:
                raise AnswerError(f"'{c.id}' quantity '{val}' is not a number.")
            if n < 0:
                raise AnswerError(f"'{c.id}' quantity cannot be negative.")
            if n == 0:
                continue                              # zero = not selected
            chosen.append((c, n))
        elif c.type == T_TEXT:
            if val is None or str(val).strip() == "":
                raise AnswerError(f"'{c.id}' needs a text value, e.g. {c.id}=ABC123")
            chosen.append((c, str(val).strip()))
        elif c.type == T_DATE:
            try:
                chosen.append((c, _parse_date(val).isoformat()))
            except ValueError as e:
                raise AnswerError(f"'{c.id}': {e}")
        else:
            chosen.append((c, None))

    if ch.type == CHOOSE_ONE:
        if len(chosen) != 1:
            raise AnswerError(f"'{ch.id}' needs exactly one choice. Valid choice IDs: " +
                              ", ".join(c.id for c in visible))
    else:
        if len(chosen) > 1 and any(c.is_none for c, _ in chosen):
            raise AnswerError("'None' cannot be combined with other choices.")
        if not chosen:
            nones = [c for c in visible if c.is_none]   # frmProdConfig pre-checks a visible None
            if nones:
                chosen = [(nones[-1], None)]
    return chosen


@dataclass
class EvalResult:
    complete: bool
    question: Optional[dict]
    selections: list[dict]            # [{question_id, choices: [(Choice, value)]}] in order
    auto: list[dict]
    error: Optional[str]
    stale: list[str]                  # answered question IDs that were not reached / no longer asked


def evaluate(model: ProductModel, region: Region, answers: list[list],
             auto_single: bool = True) -> EvalResult:
    """Replay the configuration with the given answers.

    answers: [[question_id, [[choice_ref, value], ...]], ...]
    Stops at the first question that still needs an answer (or whose stored answer is invalid).
    """
    amap = {str(q).casefold(): entries for q, entries in answers}
    used: set[str] = set()
    selected: set[str] = set()
    selections: list[dict] = []
    auto: list[dict] = []
    for ch in model.characteristics:
        visible = [c for c in ch.choices if ready_to_show(c, selected)]
        if not visible:
            continue
        entries = amap.get(ch.key)
        chosen = None
        err = None
        if entries is not None:
            used.add(ch.key)
            try:
                chosen = resolve_answer(ch, visible, [tuple(e) if isinstance(e, (list, tuple)) else (e, None)
                                                      for e in entries])
            except AnswerError as e:
                err = str(e)
        elif auto_single and ch.type == CHOOSE_ONE and len(visible) == 1:
            chosen = [(visible[0], None)]
            auto.append({"question_id": ch.id, "question": ch.question, "selected": visible[0].description})
        if chosen is None:
            stale = [q for q, _ in answers if str(q).casefold() not in used]
            return EvalResult(False, question_payload(ch, visible, region, model), selections, auto, err, stale)
        selected.add(ch.key)
        for c, _ in chosen:
            selected.add(c.key)
        selections.append({"char": ch, "choices": chosen})
    stale = [q for q, _ in answers if str(q).casefold() not in used]
    return EvalResult(True, None, selections, auto, None, stale)


def question_payload(ch: Characteristic, visible: list[Choice], reg: Region, model: ProductModel) -> dict:
    opts = []
    for c in visible:
        o: dict[str, Any] = {"id": c.id, "description": c.description}
        o["input"] = {T_CHOICE: "select", T_NUMBER: "quantity (whole number)",
                      T_TEXT: "text", T_DATE: "date (YYYY-MM-DD)"}[c.type]
        lbl = _price_label(c, reg)
        if lbl:
            o["price"] = lbl
        if c.missing_price(reg.index):
            o["price_note"] = f"NO PRICE LISTED for {reg.name} (other regions have one) - confirm with the product manager"
        if c.tip:
            o["note"] = c.tip
        if c.desc_file or c.note_file:
            o["has_documentation"] = True
        opts.append(o)
    return {
        "question_id": ch.id,
        "question": ch.question,
        "guidance": ch.tip,
        "selection_rule": "choose exactly one" if ch.type == CHOOSE_ONE
        else "choose any number (or none); quantities/text/dates use ID=value",
        "choices": opts,
    }


def build_lines(selections: list[dict], reg: Region, unit_qty: int, unit_no: Optional[int] = None) -> list[dict]:
    """Port of the Input-CCF / Proforma output loop in Engine.Auto_Open."""
    lines = []
    for s in selections:
        ch: Characteristic = s["char"]
        if not s["choices"]:
            lines.append({"unit": unit_no, "code": ch.sap_code, "description": "None", "list_price": None,
                          "quantity": None, "extended": 0.0, "on_proforma": False, "question": ch.id})
            continue
        for c, val in s["choices"]:
            desc = c.description
            if c.type in (T_DATE, T_TEXT):
                desc = f"{desc}: {val}"
            price = c.prices[reg.index]
            qty = 0
            if c.type == T_NUMBER:
                qty = int(val) * unit_qty
            if price != 0 and c.type in (T_CHOICE, T_DATE, T_TEXT):
                qty = unit_qty
            list_price: Any = price if price > 0 else ("RFQ" if price < 0 else None)
            ext = price * qty if price > 0 and qty > 0 else 0.0
            lines.append({
                "unit": unit_no, "code": c.sap_code, "description": desc, "list_price": list_price,
                "quantity": qty or None, "extended": ext,
                "on_proforma": bool(c.print and not c.is_none), "question": ch.id, "choice_id": c.id,
                "price_missing": c.missing_price(reg.index),
                "desc_file": c.desc_file, "note_file": c.note_file,
            })
    return lines


# ---------------------------------------------------------------------------
# Session storage (one JSON file per chat)
# ---------------------------------------------------------------------------
class SessionStore:
    def __init__(self, folder: str):
        self.folder = os.path.expanduser(folder)
        os.makedirs(self.folder, exist_ok=True)

    def _path(self, sid: str) -> str:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", sid or "default")[:120]
        return os.path.join(self.folder, f"{safe}.json")

    def load(self, sid: str) -> dict:
        p = self._path(sid)
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        return {"region": None, "units": [], "current": None}

    def save(self, sid: str, data: dict) -> None:
        p = self._path(sid)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1, default=str)
        os.replace(tmp, p)


def parse_choices_arg(choices: Any) -> list[list]:
    """Accept 'A, B=2, Serial=XYZ', a JSON list, or a Python list -> [[ref, value], ...]."""
    if choices is None:
        return []
    items: list[Any]
    if isinstance(choices, (list, tuple)):
        items = list(choices)
    else:
        s = str(choices).strip()
        if s.startswith("[") or s.startswith("{"):
            try:
                parsed = json.loads(s)
                items = list(parsed.items()) if isinstance(parsed, dict) else parsed
            except json.JSONDecodeError:
                items = [x for x in re.split(r"[,\n;]", s)]
        elif s.casefold() in ("", "none selected", "nothing", "skip"):
            items = []
        else:
            items = [x for x in re.split(r"[,\n;]", s)]
    out = []
    for it in items:
        if isinstance(it, (list, tuple)) and len(it) == 2:
            out.append([str(it[0]).strip(), it[1]])
        elif isinstance(it, dict):
            ref = it.get("id") or it.get("choice") or it.get("choice_id")
            out.append([str(ref).strip(), it.get("value")])
        else:
            t = str(it).strip()
            if not t:
                continue
            if "=" in t:
                a, b = t.split("=", 1)
                out.append([a.strip(), b.strip()])
            else:
                out.append([t, None])
    return out


# ---------------------------------------------------------------------------
# Open WebUI Tool
# ---------------------------------------------------------------------------
def _j(obj: Any) -> str:
    return json.dumps(obj, indent=1, default=str, ensure_ascii=False)


class Tools:
    class Valves(BaseModel):
        CONFIGURATOR_FOLDER: str = Field(
            default="~/ProductConfigurator/configurators",
            description="Folder holding the '<PRODUCT>-Product Configurator.xls' workbooks",
        )
        DOCS_FOLDER: str = Field(
            default="~/ProductConfigurator/Product Descriptions and Sales Notes",
            description="Folder holding the product description / sales note files referenced in columns N and O",
        )
        STATE_FOLDER: str = Field(default="~/ProductConfigurator/sessions",
                                  description="Where per-chat configuration progress is saved")
        EXPORT_FOLDER: str = Field(default="~/ProductConfigurator/quotes",
                                   description="Where exported quote spreadsheets are written")
        AUTO_SELECT_SINGLE_CHOICE: bool = Field(
            default=True, description="Automatically answer 'Choose One' questions that have only one available choice")

    def __init__(self):
        self.valves = self.Valves()

    # -- helpers ----------------------------------------------------------
    def _store(self) -> SessionStore:
        return SessionStore(self.valves.STATE_FOLDER)

    @staticmethod
    def _sid(meta: Optional[dict], user: Optional[dict]) -> str:
        meta = meta or {}
        return str(meta.get("chat_id") or meta.get("session_id") or (user or {}).get("id") or "default")

    def _model(self, product: str) -> ProductModel:
        prods = find_products(self.valves.CONFIGURATOR_FOLDER)
        if not prods:
            raise ConfiguratorError(f"No '*-Product Configurator.xls' workbooks found in {self.valves.CONFIGURATOR_FOLDER}")
        key = {k.casefold(): k for k in prods}.get(str(product).strip().casefold())
        if not key:
            raise ConfiguratorError(f"Unknown product '{product}'. Available: {', '.join(prods)}")
        return load_model(prods[key])

    def _usable(self, model: ProductModel, reg: Region) -> None:
        errs = model.errors + model.region_errors.get(reg.index, [])
        if errs:
            raise ConfiguratorError(
                f"The {model.product} workbook has errors that must be fixed in Excel first:\n- " + "\n- ".join(errs[:15]))

    def _progress(self, sess: dict) -> dict:
        cur = sess["current"]
        model = self._model(cur["product"])
        reg = model.region(sess["region"])
        res = evaluate(model, reg, cur["answers"], self.valves.AUTO_SELECT_SINGLE_CHOICE)
        # Drop answers that are no longer reachable so they are not silently re-applied later
        if res.stale and res.complete:
            cur["answers"] = [a for a in cur["answers"] if a[0] not in res.stale]
        lines = build_lines(res.selections, reg, 1)
        total = sum(l["extended"] for l in lines)
        out: dict[str, Any] = {
            "product": model.product,
            "region": reg.name,
            "unit_price_so_far": format_money(total, reg.currency),
            "rfq_items": [l["description"] for l in lines if l["list_price"] == "RFQ"],
        }
        missing = [l["description"] for l in lines if l.get("price_missing")]
        if missing:
            out["price_warning"] = (f"No {reg.name} price is listed for: " + "; ".join(missing) +
                                    ". The total is understated - tell the user.")
        if res.auto:
            out["auto_selected"] = res.auto
        if res.error:
            out["answer_error"] = res.error
        if res.complete:
            out["status"] = "complete"
            out["next_step"] = ("Configuration is complete. Show the summary, confirm with the user, then call "
                                "finish_unit with the number of identical units.")
            out["configured_items"] = [
                {"code": l["code"], "description": l["description"],
                 "price": format_money(l["list_price"], reg.currency) if isinstance(l["list_price"], float)
                 else l["list_price"]}
                for l in lines]
        else:
            q = res.question
            prev = cur.get("previous", {}).get(q["question_id"].casefold())
            if prev:
                q["previous_answer"] = [p[0] if p[1] in (None, "") else f"{p[0]}={p[1]}" for p in prev]
            out["status"] = "question"
            out["next_question"] = q
            out["answered_count"] = len(res.selections)
        return out

    # -- tools ------------------------------------------------------------
    def list_products(self, __user__: Optional[dict] = None, __metadata__: Optional[dict] = None) -> str:
        """
        List the product configurators that are available, with their pricing regions.
        Call this first when the user wants to configure or quote a product.
        """
        try:
            prods = find_products(self.valves.CONFIGURATOR_FOLDER)
            out = []
            for name, path in prods.items():
                try:
                    m = load_model(path)
                    out.append({
                        "product": name,
                        "regions": [r.name for r in m.regions],
                        "effective": f"{m.effective_start.date() if m.effective_start else '?'} to "
                                     f"{m.effective_end.date() if m.effective_end else '?'}",
                        "warnings": m.warnings,
                        "workbook_errors": len(m.errors),
                    })
                except Exception as e:  # noqa: BLE001
                    out.append({"product": name, "error": str(e)})
            return _j({"products": out} if out else
                      {"error": f"No configurators found in {self.valves.CONFIGURATOR_FOLDER}"})
        except Exception as e:  # noqa: BLE001
            return _j({"error": str(e)})

    def start_configuration(self, product: str, region: str = "",
                            __user__: Optional[dict] = None, __metadata__: Optional[dict] = None) -> str:
        """
        Start configuring a new unit of a product. Returns the first question to ask the user.
        All units in one quote must use the same pricing region (currency).
        :param product: Product configurator name from list_products, e.g. "SPC".
        :param region: Pricing region name from list_products, e.g. "US / Canada / Mexico". Leave empty to keep the quote's region.
        """
        try:
            store, sid = self._store(), self._sid(__metadata__, __user__)
            sess = store.load(sid)
            model = self._model(product)
            if sess["units"] and sess["region"] is not None:
                fixed = sess["region"]
                if region and model.region(region).name != fixed:
                    return _j({"error": f"This quote already uses '{fixed}' pricing; all units must use the same region."})
                region = fixed
            elif not region and len(model.regions) > 1:
                return _j({"error": "Ask the user which pricing region to use.",
                           "regions": [r.name for r in model.regions]})
            reg = model.region(region)
            self._usable(model, reg)
            sess["region"] = reg.name
            sess["current"] = {"product": model.product, "answers": [], "previous": {}, "editing_unit": None}
            out = self._progress(sess)
            store.save(sid, sess)
            if model.warnings:
                out["workbook_warnings"] = model.warnings
            return _j(out)
        except Exception as e:  # noqa: BLE001
            return _j({"error": str(e)})

    def answer_question(self, question_id: str, choices: str,
                        __user__: Optional[dict] = None, __metadata__: Optional[dict] = None) -> str:
        """
        Record the user's answer to a configuration question and get the next question.
        Can also change an answer to an earlier question; later answers are then re-asked.
        :param question_id: The question_id of the question being answered.
        :param choices: Comma-separated choice IDs. For quantity, text or date inputs use ID=value (e.g. "BLADE-V=4, SERIAL_NUMBER=AB123"). Use an empty string to select nothing on a 'choose any' question.
        """
        try:
            store, sid = self._store(), self._sid(__metadata__, __user__)
            sess = store.load(sid)
            cur = sess.get("current")
            if not cur:
                return _j({"error": "No configuration in progress. Call start_configuration first."})
            model = self._model(cur["product"])
            ch = model.by_key.get(str(question_id).strip().casefold())
            if not isinstance(ch, Characteristic):
                return _j({"error": f"'{question_id}' is not a question ID in {model.product}."})
            entries = parse_choices_arg(choices)
            reg = model.region(sess["region"])
            # Validate against the choices currently visible for this question
            probe = evaluate(model, reg, [a for a in cur["answers"] if a[0].casefold() != ch.key],
                             self.valves.AUTO_SELECT_SINGLE_CHOICE)
            reached = {s["char"].key for s in probe.selections}
            if probe.question and probe.question["question_id"].casefold() != ch.key and ch.key not in reached:
                return _j({"error": f"'{ch.id}' is not the current question. Answer "
                                    f"'{probe.question['question_id']}' first.",
                           "current_question": probe.question})
            if probe.complete and ch.key not in reached:
                return _j({"error": f"'{ch.id}' does not apply to this configuration."})
            selected = set()
            for s in probe.selections:
                if s["char"].key == ch.key:
                    break
                selected.add(s["char"].key)
                selected.update(c.key for c, _ in s["choices"])
            visible = [c for c in ch.choices if ready_to_show(c, selected)]
            try:
                chosen = resolve_answer(ch, visible, [tuple(e) for e in entries])
            except AnswerError as e:
                return _j({"answer_error": str(e), "question": question_payload(ch, visible, reg, model)})
            canon = [[c.id, v] for c, v in chosen]
            ids = [a[0].casefold() for a in cur["answers"]]
            if ch.key in ids:
                i = ids.index(ch.key)
                for q, ent in cur["answers"][i + 1:]:
                    cur.setdefault("previous", {})[q.casefold()] = ent
                cur["answers"] = cur["answers"][:i] + [[ch.id, canon]]
            else:
                cur["answers"].append([ch.id, canon])
            out = self._progress(sess)
            store.save(sid, sess)
            return _j(out)
        except Exception as e:  # noqa: BLE001
            return _j({"error": str(e)})

    def go_back(self, __user__: Optional[dict] = None, __metadata__: Optional[dict] = None) -> str:
        """
        Undo the most recent answer and return to that question (like the Back button).
        """
        try:
            store, sid = self._store(), self._sid(__metadata__, __user__)
            sess = store.load(sid)
            cur = sess.get("current")
            if not cur or not cur["answers"]:
                return _j({"error": "Nothing to go back to."})
            q, ent = cur["answers"].pop()
            cur.setdefault("previous", {})[q.casefold()] = ent
            out = self._progress(sess)
            store.save(sid, sess)
            return _j(out)
        except Exception as e:  # noqa: BLE001
            return _j({"error": str(e)})

    def configuration_status(self, __user__: Optional[dict] = None, __metadata__: Optional[dict] = None) -> str:
        """
        Show the unit being configured: answers so far, running unit price, and the current question.
        """
        try:
            sess = self._store().load(self._sid(__metadata__, __user__))
            if not sess.get("current"):
                return _j({"status": "idle", "units_in_quote": len(sess["units"])})
            out = self._progress(sess)
            model = self._model(sess["current"]["product"])
            reg = model.region(sess["region"])
            res = evaluate(model, reg, sess["current"]["answers"], self.valves.AUTO_SELECT_SINGLE_CHOICE)
            out["answers_so_far"] = [
                {"question": s["char"].question, "question_id": s["char"].id,
                 "selected": [c.description + (f" = {v}" if v not in (None, "") else "") for c, v in s["choices"]]
                 or ["None"]}
                for s in res.selections]
            return _j(out)
        except Exception as e:  # noqa: BLE001
            return _j({"error": str(e)})

    def explain_choice(self, choice_id: str, product: str = "",
                       __user__: Optional[dict] = None, __metadata__: Optional[dict] = None) -> str:
        """
        Get details about a question or choice: notes, prices by region, its Ask If rule, and the
        product description / sales note documents to look up in the knowledge base.
        :param choice_id: A choice ID or question ID.
        :param product: Product name; defaults to the product being configured.
        """
        try:
            sess = self._store().load(self._sid(__metadata__, __user__))
            product = product or (sess.get("current") or {}).get("product", "")
            if not product and sess.get("units"):
                product = sess["units"][-1]["product"]
            if not product:
                prods = find_products(self.valves.CONFIGURATOR_FOLDER)
                if len(prods) == 1:
                    product = next(iter(prods))
            model = self._model(product)
            obj = model.by_key.get(str(choice_id).strip().casefold())
            if obj is None:
                return _j({"error": f"'{choice_id}' not found in {model.product}."})
            if isinstance(obj, Characteristic):
                return _j({"question_id": obj.id, "question": obj.question, "guidance": obj.tip,
                           "rule": obj.type, "row": obj.row,
                           "all_choices": [c.id for c in obj.choices]})
            docs = []
            for f in (obj.desc_file, obj.note_file):
                if f:
                    full = os.path.join(os.path.expanduser(self.valves.DOCS_FOLDER), f.replace("\\", os.sep))
                    docs.append({"file": f, "found_on_disk": os.path.exists(full)})
            return _j({
                "choice_id": obj.id, "description": obj.description, "sap_code": obj.sap_code,
                "sap_description": obj.sap_description, "note": obj.tip, "input": obj.type,
                "shown_when": obj.ask_if_raw, "printed_on_proforma": obj.print, "row": obj.row,
                "prices": {r.name: (format_money(obj.prices[r.index], r.currency) if obj.prices[r.index] > 0
                                    else "RFQ" if obj.prices[r.index] < 0
                                    else "NOT LISTED" if obj.missing_price(r.index)
                                    else "N/A" if obj.price_na[r.index] else "included/none")
                           for r in model.regions},
                "documents": docs,
                "tip": "Search the knowledge base for the document names above for full product details.",
            })
        except Exception as e:  # noqa: BLE001
            return _j({"error": str(e)})

    def finish_unit(self, quantity: int = 1,
                    __user__: Optional[dict] = None, __metadata__: Optional[dict] = None) -> str:
        """
        Add the completed configuration to the quote as a unit with the given quantity of identical systems.
        :param quantity: Number of identical units (default 1). Use 0 to discard this configuration.
        """
        try:
            store, sid = self._store(), self._sid(__metadata__, __user__)
            sess = store.load(sid)
            cur = sess.get("current")
            if not cur:
                return _j({"error": "No configuration in progress."})
            model = self._model(cur["product"])
            reg = model.region(sess["region"])
            res = evaluate(model, reg, cur["answers"], self.valves.AUTO_SELECT_SINGLE_CHOICE)
            if not res.complete:
                return _j({"error": "The configuration is not complete yet.", "next_question": res.question})
            qty = int(quantity)
            editing = cur.get("editing_unit")
            if editing:
                sess["units"] = [u for u in sess["units"] if u["unit"] != editing]
            if qty > 0:
                number = editing or (max([u["unit"] for u in sess["units"]], default=0) + 1)
                used = {s["char"].key for s in res.selections}
                sess["units"].append({"unit": number, "product": model.product, "quantity": qty,
                                      "answers": [a for a in cur["answers"] if a[0].casefold() in used]})
                sess["units"].sort(key=lambda u: u["unit"])
            sess["current"] = None
            if not sess["units"]:
                sess["region"] = None
            store.save(sid, sess)
            return self.get_quote(__user__=__user__, __metadata__=__metadata__)
        except Exception as e:  # noqa: BLE001
            return _j({"error": str(e)})

    def manage_unit(self, action: str, unit_number: int, quantity: int = 1,
                    __user__: Optional[dict] = None, __metadata__: Optional[dict] = None) -> str:
        """
        Change a unit already in the quote.
        :param action: "edit" (re-run its configuration), "copy" (start a new unit like it), "delete", or "quantity" (change how many).
        :param unit_number: The unit number shown in the quote.
        :param quantity: New quantity when action is "quantity".
        """
        try:
            store, sid = self._store(), self._sid(__metadata__, __user__)
            sess = store.load(sid)
            unit = next((u for u in sess["units"] if u["unit"] == int(unit_number)), None)
            if not unit:
                return _j({"error": f"Unit {unit_number} is not in the quote."})
            a = action.strip().lower()
            if a == "delete" or (a == "quantity" and int(quantity) <= 0):
                sess["units"].remove(unit)
                if not sess["units"]:
                    sess["region"] = None
                store.save(sid, sess)
                return self.get_quote(__user__=__user__, __metadata__=__metadata__)
            if a == "quantity":
                unit["quantity"] = int(quantity)
                store.save(sid, sess)
                return self.get_quote(__user__=__user__, __metadata__=__metadata__)
            if a in ("edit", "copy"):
                sess["current"] = {"product": unit["product"], "answers": [list(x) for x in unit["answers"]],
                                   "previous": {}, "editing_unit": unit["unit"] if a == "edit" else None}
                out = self._progress(sess)
                store.save(sid, sess)
                out["note"] = ("All previous answers were re-applied. Use answer_question on any earlier "
                               "question_id to change it, then finish_unit.")
                return _j(out)
            return _j({"error": "action must be edit, copy, delete or quantity"})
        except Exception as e:  # noqa: BLE001
            return _j({"error": str(e)})

    def _quote_data(self, sess: dict) -> dict:
        units, all_lines = [], []
        currency, region_name = "", sess.get("region")
        grand = 0.0
        for u in sess["units"]:
            model = self._model(u["product"])
            reg = model.region(region_name)
            currency = reg.currency
            res = evaluate(model, reg, u["answers"], self.valves.AUTO_SELECT_SINGLE_CHOICE)
            lines = build_lines(res.selections, reg, u["quantity"], u["unit"])
            subtotal = sum(l["extended"] for l in lines)
            grand += subtotal
            all_lines.extend(lines)
            units.append({"unit": u["unit"], "product": u["product"], "quantity": u["quantity"],
                          "complete": res.complete, "subtotal": subtotal,
                          "rfq_items": [l["description"] for l in lines if l["list_price"] == "RFQ"],
                          "missing_prices": [l["description"] for l in lines if l.get("price_missing")],
                          "lines": lines,
                          "changed_rules": None if res.complete else
                          "The workbook changed and this unit needs new answers - use manage_unit edit."})
        return {"region": region_name, "currency": currency, "units": units, "lines": all_lines, "total": grand}

    def get_quote(self, __user__: Optional[dict] = None, __metadata__: Optional[dict] = None) -> str:
        """
        Show the full quote: every unit with its line items (SAP code, description, list price, quantity) and totals.
        """
        try:
            sess = self._store().load(self._sid(__metadata__, __user__))
            if not sess["units"]:
                return _j({"quote": "empty"})
            q = self._quote_data(sess)
            cur = q["currency"]
            return _j({
                "region": q["region"],
                "units": [{
                    "unit": u["unit"], "product": u["product"], "quantity": u["quantity"],
                    "subtotal": format_money(u["subtotal"], cur),
                    "rfq_items": u["rfq_items"],
                    **({"price_warning": "No price listed in this region for: " + "; ".join(u["missing_prices"])
                        + ". Subtotal is understated."} if u["missing_prices"] else {}),
                    **({"warning": u["changed_rules"]} if u["changed_rules"] else {}),
                    "lines": [{
                        "code": l["code"], "description": l["description"],
                        "list_price": format_money(l["list_price"], cur) if isinstance(l["list_price"], float)
                        else l["list_price"],
                        "qty": l["quantity"],
                        **({"note": "price not listed for this region"} if l.get("price_missing") else {}),
                        "extended": format_money(l["extended"], cur) if l["extended"] else None,
                    } for l in u["lines"]],
                } for u in q["units"]],
                "equipment_list_total": format_money(q["total"], cur),
                "note": "RFQ items are priced on request and are not included in the total.",
            })
        except Exception as e:  # noqa: BLE001
            return _j({"error": str(e)})

    def export_quote(self, customer_name: str = "",
                     __user__: Optional[dict] = None, __metadata__: Optional[dict] = None) -> str:
        """
        Save the quote as an Excel file (Input-CCF style line items plus a Proforma sheet) and return its path.
        :param customer_name: Customer or company name used in the file name and header.
        """
        try:
            import openpyxl
            from openpyxl.styles import Font

            sess = self._store().load(self._sid(__metadata__, __user__))
            if not sess["units"]:
                return _j({"error": "The quote is empty."})
            q = self._quote_data(sess)
            wb = openpyxl.Workbook()
            for title, proforma_only in (("Input-CCF", False), ("Proforma", True)):
                ws = wb.active if not proforma_only else wb.create_sheet()
                ws.title = title
                ws.append([f"Customer: {customer_name}", "", f"Region: {q['region']}", "",
                           f"Date: {_dt.date.today().isoformat()}"])
                ws.append([])
                ws.append(["UNIT", "PRICE BOOK CODE", "DESCRIPTION", "LIST PRICE", "QTY", "EXT. PRICE"])
                for c in ws[3]:
                    c.font = Font(bold=True)
                for l in q["lines"]:
                    if proforma_only and not l["on_proforma"]:
                        continue
                    ws.append([l["unit"], l["code"], l["description"], l["list_price"], l["quantity"],
                               l["extended"] or None])
                ws.append([])
                ws.append(["", "", "EQUIPMENT LIST PRICE", "", "", q["total"]])
                for row in ws.iter_rows(min_row=4, min_col=4, max_col=6):
                    for c in row:
                        if isinstance(c.value, float):
                            c.number_format = f'"{q["currency"]}"#,##0'
                for col, w in zip("ABCDEF", (6, 60, 55, 14, 6, 14)):
                    ws.column_dimensions[col].width = w
            folder = os.path.expanduser(self.valves.EXPORT_FOLDER)
            os.makedirs(folder, exist_ok=True)
            name = re.sub(r"[^A-Za-z0-9 _.-]", "", f"CCF {customer_name} {_dt.date.today():%d%b%y}").strip()
            path = os.path.join(folder, f"{name}.xlsx")
            i = 1
            while os.path.exists(path):
                path = os.path.join(folder, f"{name}_{i}.xlsx")
                i += 1
            wb.save(path)
            return _j({"saved": path, "units": len(q["units"]), "total": format_money(q["total"], q["currency"])})
        except Exception as e:  # noqa: BLE001
            return _j({"error": str(e)})

    def new_quote(self, __user__: Optional[dict] = None, __metadata__: Optional[dict] = None) -> str:
        """
        Clear the quote and any configuration in progress for this chat, to start over.
        """
        store, sid = self._store(), self._sid(__metadata__, __user__)
        store.save(sid, {"region": None, "units": [], "current": None})
        return _j({"status": "Quote cleared."})


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------
def _cli_validate(target: str) -> int:
    paths = list(find_products(target).values()) if os.path.isdir(target) else [target]
    if not paths:
        print(f"No '*-Product Configurator.xls' files in {target}")
        return 1
    bad = 0
    for p in paths:
        m = compile_workbook(p)
        n_choices = sum(len(c.choices) for c in m.characteristics)
        print(f"\n== {m.product}  ({os.path.basename(p)})")
        print(f"   {len(m.characteristics)} questions, {n_choices} choices, regions: "
              + ", ".join(f"{r.name} [{r.currency}]" for r in m.regions))
        for e in m.errors:
            print(f"   ERROR   {e}")
        for i, errs in m.region_errors.items():
            for e in errs:
                print(f"   ERROR   [{m.regions[i].name}] {e}")
        for w in m.warnings:
            print(f"   warning {w}")
        allc = [c for ch in m.characteristics for c in ch.choices]
        for r in m.regions:
            miss = [c for c in allc if c.missing_price(r.index)]
            if miss:
                print(f"   warning [{r.name}] {len(miss)} priced items have no price in this region "
                      f"(e.g. rows {', '.join(str(c.row) for c in miss[:5])})")
        if not m.errors and not m.region_errors:
            print("   OK - no errors")
        bad += bool(m.errors or m.region_errors)
    return 1 if bad else 0


def _cli_tree(path: str) -> int:
    m = compile_workbook(path)
    for ch in m.characteristics:
        print(f"\n[{ch.row}] {ch.id}  ({ch.type}{'' if ch.print else ', not printed'})")
        print(f"      Q: {ch.question}")
        for c in ch.choices:
            ask = c.ask_if_raw
            print(f"   - {c.id:<38} {c.type:<7} if {ask:<40} {c.description[:50]}")
    return 0


def _cli_run(folder: str) -> int:
    import tempfile

    t = Tools()
    t.valves.CONFIGURATOR_FOLDER = folder
    t.valves.STATE_FOLDER = tempfile.mkdtemp()
    meta = {"chat_id": "cli"}
    prods = json.loads(t.list_products(__metadata__=meta))
    print(_j(prods))
    product = input("\nProduct: ").strip()
    model = t._model(product)
    for i, r in enumerate(model.regions):
        print(f"  {i}: {r.name} [{r.currency}]")
    region = input("Region number: ").strip() or "0"
    out = json.loads(t.start_configuration(product, region, __metadata__=meta))
    while True:
        if "error" in out:
            print("ERROR:", out["error"])
            if "next_question" not in out:
                return 1
        for a in out.get("auto_selected", []):
            print(f"  (auto) {a['question']} -> {a['selected']}")
        if out.get("answer_error"):
            print("  !!", out["answer_error"])
        if out.get("status") == "complete":
            print("\nConfiguration complete. Unit price:", out["unit_price_so_far"])
            qty = input("Quantity of identical units [1]: ").strip() or "1"
            print(t.finish_unit(int(qty), __metadata__=meta))
            return 0
        q = out.get("next_question") or out.get("question")
        print(f"\n[{q['question_id']}] {q['question']}   ({q['selection_rule']})  so far: {out.get('unit_price_so_far','')}")
        for c in q["choices"]:
            extra = f"  {c['price']}" if c.get("price") else ""
            kind = "" if c["input"] == "select" else f"  <{c['input']}>"
            print(f"    {c['id']:<36} {c['description']}{extra}{kind}")
        ans = input("Answer (IDs, comma-separated; 'back' to undo): ").strip()
        if ans.lower() == "back":
            out = json.loads(t.go_back(__metadata__=meta))
        else:
            out = json.loads(t.answer_question(q["question_id"], ans, __metadata__=meta))


if __name__ == "__main__":
    if len(sys.argv) < 3 or sys.argv[1] not in ("validate", "tree", "run"):
        print(__doc__)
        sys.exit(2)
    cmd, arg = sys.argv[1], sys.argv[2]
    sys.exit({"validate": _cli_validate, "tree": _cli_tree, "run": _cli_run}[cmd](arg))
