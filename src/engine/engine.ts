// Configurator engine: a TypeScript port of the reference Python engine (tools/reference_engine.py),
// which itself ports Engine.xls (RunEngine / ReadyToShow / frmProdConfig / output loop).
// Behavior must stay identical to the reference: tests/equivalence.test.ts checks thousands of
// random configurations against it.

import type { Answers, Characteristic, Choice, Entry, ProductModel, Region } from "./types";

const key = (s: string) => s.trim().toLowerCase();
export const isNone = (c: Choice) => c.description.toLowerCase() === "none";

/** Port of ReadyToShow: does the choice's Ask If rule pass given what is selected so far? */
export function readyToShow(c: Choice, selected: Set<string>): boolean {
  const isSel = (k: string) => k === "any" || selected.has(k);
  if (!c.not) return c.and ? c.askIf.every(isSel) : c.askIf.some(isSel);
  return c.and ? c.askIf.some((k) => !isSel(k)) : !c.askIf.some(isSel);
}

/** True when this region has no price (blank or N/A) but another region prices the item. */
export function missingPrice(c: Choice, regionIndex: number): boolean {
  const blank = c.priceBlank.length ? c.priceBlank[regionIndex] : false;
  return (blank || c.priceNa[regionIndex]) && c.prices.some((p) => p > 0);
}

export class AnswerError extends Error {}

export type Chosen = { choice: Choice; value: string | number | null };

function parseDate(v: unknown): string {
  const s = String(v ?? "").trim();
  const iso = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s);
  if (iso) {
    const d = new Date(Date.UTC(+iso[1], +iso[2] - 1, +iso[3]));
    if (d.getUTCMonth() === +iso[2] - 1) return s;
  }
  const us = /^(\d{1,2})\/(\d{1,2})\/(\d{4})$/.exec(s);
  if (us) return `${us[3]}-${us[1].padStart(2, "0")}-${us[2].padStart(2, "0")}`;
  throw new AnswerError(`'${s}' is not a date (use YYYY-MM-DD)`);
}

/** Validate an answer for one question (port of resolve_answer). */
export function resolveAnswer(ch: Characteristic, visible: Choice[], entries: Entry[]): Chosen[] {
  const find = (ref: string, pool: Choice[]): Choice[] => {
    const k = key(ref);
    for (const get of [
      (c: Choice) => c.id,
      (c: Choice) => c.description,
      (c: Choice) => c.sapCode,
      (c: Choice) => c.sapDescription,
    ]) {
      const hits = pool.filter((c) => (get(c) || "").toLowerCase() === k);
      if (hits.length) return hits;
    }
    return [];
  };

  const chosen: Chosen[] = [];
  for (const [ref, val] of entries) {
    if (ref == null || String(ref).trim() === "") continue;
    const hits = find(String(ref), visible);
    if (hits.length > 1)
      throw new AnswerError(`'${ref}' is ambiguous; use one of the choice IDs: ${hits.map((h) => h.id).join(", ")}`);
    if (!hits.length) {
      if (find(String(ref), ch.choices).length)
        throw new AnswerError(`'${ref}' is not available for this configuration (its Ask If rule is not met).`);
      throw new AnswerError(`'${ref}' is not a choice for '${ch.id}'.`);
    }
    const c = hits[0];
    if (chosen.some((x) => x.choice === c)) continue;
    const empty = val == null || String(val).trim() === "";
    if (c.type === "Number") {
      if (empty) throw new AnswerError(`'${c.description}' needs a whole-number quantity.`);
      const f = Number(String(val).trim());
      if (!Number.isFinite(f)) throw new AnswerError(`'${c.description}' quantity '${val}' is not a number.`);
      const n = Math.trunc(f);
      if (n < 0) throw new AnswerError(`'${c.description}' quantity cannot be negative.`);
      if (n === 0) continue; // zero = not selected
      chosen.push({ choice: c, value: n });
    } else if (c.type === "Text") {
      if (empty) throw new AnswerError(`'${c.description}' needs a text value.`);
      chosen.push({ choice: c, value: String(val).trim() });
    } else if (c.type === "Date") {
      chosen.push({ choice: c, value: parseDate(val) });
    } else {
      chosen.push({ choice: c, value: null });
    }
  }

  if (ch.type === "Choose One") {
    if (chosen.length !== 1) throw new AnswerError(`'${ch.question}' needs exactly one choice.`);
  } else {
    if (chosen.length > 1 && chosen.some((x) => isNone(x.choice)))
      throw new AnswerError("'None' cannot be combined with other choices.");
    if (!chosen.length) {
      const nones = visible.filter(isNone); // frmProdConfig pre-checks a visible None
      if (nones.length) return [{ choice: nones[nones.length - 1], value: null }];
    }
  }
  return chosen;
}

export interface Selection {
  char: Characteristic;
  choices: Chosen[];
  auto: boolean;
}

export interface EvalResult {
  complete: boolean;
  /** The next question that needs an answer (or whose stored answer is invalid). */
  question: Characteristic | null;
  visible: Choice[];
  selections: Selection[];
  error: string | null;
  /** Answered question IDs that are no longer asked. */
  stale: string[];
}

/** Replay a configuration with the given answers (port of evaluate). */
export function evaluate(model: ProductModel, answers: Answers, autoSingle = true): EvalResult {
  const amap = new Map<string, Entry[]>();
  for (const [q, entries] of answers) amap.set(key(q), entries);
  const used = new Set<string>();
  const selected = new Set<string>();
  const selections: Selection[] = [];
  const staleOf = () => answers.map(([q]) => q).filter((q) => !used.has(key(q)));

  for (const ch of model.characteristics) {
    const visible = ch.choices.filter((c) => readyToShow(c, selected));
    if (!visible.length) continue;
    const ck = key(ch.id);
    const entries = amap.get(ck);
    let chosen: Chosen[] | null = null;
    let err: string | null = null;
    let auto = false;
    if (entries !== undefined) {
      used.add(ck);
      try {
        chosen = resolveAnswer(ch, visible, entries);
      } catch (e) {
        if (!(e instanceof AnswerError)) throw e;
        err = e.message;
      }
    } else if (autoSingle && ch.type === "Choose One" && visible.length === 1) {
      chosen = [{ choice: visible[0], value: null }];
      auto = true;
    }
    if (chosen === null) {
      return { complete: false, question: ch, visible, selections, error: err, stale: staleOf() };
    }
    selected.add(ck);
    for (const x of chosen) selected.add(key(x.choice.id));
    selections.push({ char: ch, choices: chosen, auto });
  }
  return { complete: true, question: null, visible: [], selections, error: null, stale: staleOf() };
}

export interface QuoteLine {
  unit: number | null;
  code: string;
  description: string;
  listPrice: number | "RFQ" | null;
  quantity: number | null;
  extended: number;
  onProforma: boolean;
  question: string;
  choiceId?: string;
  priceMissing?: boolean;
}

/** Port of the Input-CCF / Proforma output loop (build_lines). */
export function buildLines(selections: Selection[], region: Region, unitQty: number, unitNo: number | null = null): QuoteLine[] {
  const lines: QuoteLine[] = [];
  for (const s of selections) {
    const ch = s.char;
    if (!s.choices.length) {
      lines.push({ unit: unitNo, code: ch.sapCode, description: "None", listPrice: null, quantity: null, extended: 0, onProforma: false, question: ch.id });
      continue;
    }
    for (const { choice: c, value } of s.choices) {
      let desc = c.description;
      if (c.type === "Date" || c.type === "Text") desc = `${desc}: ${value}`;
      const price = c.prices[region.index];
      let qty = 0;
      if (c.type === "Number") qty = Number(value) * unitQty;
      if (price !== 0 && c.type !== "Number") qty = unitQty;
      const listPrice = price > 0 ? price : price < 0 ? "RFQ" : null;
      const ext = price > 0 && qty > 0 ? price * qty : 0;
      lines.push({
        unit: unitNo, code: c.sapCode, description: desc, listPrice, quantity: qty || null, extended: ext,
        onProforma: c.print && !isNone(c), question: ch.id, choiceId: c.id, priceMissing: missingPrice(c, region.index),
      });
    }
  }
  return lines;
}

export function formatMoney(v: number, currency: string): string {
  return `${currency}${Math.round(v).toLocaleString("en-US")}`;
}

export function expired(model: ProductModel, today = new Date()): boolean {
  return !!model.effectiveEnd && new Date(model.effectiveEnd) < today;
}
