// Quotes, units and product loading. Quotes persist in localStorage on the device.
import type { Answers, ProductIndexEntry, ProductModel } from "./engine/types";
import { buildLines, evaluate, type QuoteLine } from "./engine/engine";
import index from "./data/products/index.json";

export const productIndex = index as ProductIndexEntry[];

const loaders = import.meta.glob<{ default: ProductModel }>(["./data/products/*.json", "!./data/products/index.json"]);
const cache = new Map<string, ProductModel>();

export async function loadProduct(product: string): Promise<ProductModel> {
  const hit = cache.get(product);
  if (hit) return hit;
  const entry = productIndex.find((p) => p.product === product);
  const loader = entry && loaders[`./data/products/${entry.file}`];
  if (!loader) throw new Error(`Unknown product ${product}`);
  const model = (await loader()).default;
  cache.set(product, model);
  return model;
}
export const cachedProduct = (p: string) => cache.get(p);

export interface Unit {
  id: string;
  product: string;
  region: number;
  quantity: number;
  answers: Answers;
  label: string;
}

export interface Quote {
  id: string;
  customer: string;
  reference: string;
  createdAt: string;
  updatedAt: string;
  units: Unit[];
}

export const uid = () => Math.random().toString(36).slice(2, 10) + Date.now().toString(36).slice(-4);

const KEY = "pc.quotes.v1";
let memory: Quote[] = [];

export function loadQuotes(): Quote[] {
  try {
    const s = localStorage.getItem(KEY);
    if (s) return JSON.parse(s);
  } catch {
    /* storage unavailable (private mode or sandboxed preview) */
  }
  return memory;
}

export function saveQuotes(quotes: Quote[]): void {
  memory = quotes;
  try {
    localStorage.setItem(KEY, JSON.stringify(quotes));
  } catch {
    /* keep in memory only */
  }
}

export function newQuote(): Quote {
  const now = new Date().toISOString();
  return { id: uid(), customer: "", reference: "", createdAt: now, updatedAt: now, units: [] };
}

/** Quote lines for one unit, or null if the product isn't loaded or the unit is incomplete. */
export function unitLines(u: Unit, unitNo: number): QuoteLine[] | null {
  const model = cachedProduct(u.product);
  if (!model) return null;
  const res = evaluate(model, u.answers);
  if (!res.complete) return null;
  return buildLines(res.selections, model.regions[u.region], u.quantity, unitNo);
}

export interface Totals {
  byCurrency: Record<string, number>;
  rfq: number;
  missing: number;
}

export function quoteTotals(q: Quote): Totals {
  const t: Totals = { byCurrency: {}, rfq: 0, missing: 0 };
  q.units.forEach((u, i) => {
    const model = cachedProduct(u.product);
    const lines = unitLines(u, i + 1);
    if (!model || !lines) return;
    const cur = model.regions[u.region].currency;
    for (const l of lines) {
      t.byCurrency[cur] = (t.byCurrency[cur] ?? 0) + l.extended;
      if (l.listPrice === "RFQ") t.rfq++;
      if (l.priceMissing) t.missing++;
    }
  });
  return t;
}

/** Short label for a unit: the first few selected choices, e.g. "DCS-2500 · 6' wide". */
export function unitSummary(u: Unit): string {
  const model = cachedProduct(u.product);
  if (!model) return u.product;
  const res = evaluate(model, u.answers);
  const parts = res.selections
    .flatMap((s) => s.choices.map((c) => c.choice.description))
    .filter((d) => d.toLowerCase() !== "none")
    .slice(0, 3);
  return parts.join(" · ") || u.product;
}
