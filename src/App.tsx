import { useEffect, useMemo, useState } from "react";
import { Configure, Stepper } from "./Configure";
import { expired, formatMoney } from "./engine/engine";
import type { ProductModel } from "./engine/types";
import { LinesTable } from "./LinesTable";
import {
  cachedProduct, loadProduct, loadQuotes, newQuote, productIndex, quoteTotals, saveQuotes, uid,
  unitLines, unitSummary, type Quote, type Unit,
} from "./store";

type View =
  | { name: "home" }
  | { name: "quote"; quoteId: string }
  | { name: "pick"; quoteId: string }
  | { name: "configure"; quoteId: string; unit: Unit; isNew: boolean };

// Inside a sandboxed preview frame, printing and downloads are blocked.
const framed = (() => { try { return window.top !== window.self; } catch { return true; } })();

const fmtDate = (iso: string) => new Date(iso).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });

function totalsText(q: Quote): string {
  const t = quoteTotals(q);
  const parts = Object.entries(t.byCurrency).map(([c, v]) => formatMoney(v, c));
  return parts.join(" + ") || "—";
}

export function App() {
  const [ready, setReady] = useState(false);
  const [quotes, setQuotes] = useState<Quote[]>(() => loadQuotes());
  const [view, setView] = useState<View>({ name: "home" });

  useEffect(() => {
    Promise.all(productIndex.map((p) => loadProduct(p.product))).then(() => setReady(true));
  }, []);

  const update = (q: Quote) => {
    const next = quotes.some((x) => x.id === q.id)
      ? quotes.map((x) => (x.id === q.id ? { ...q, updatedAt: new Date().toISOString() } : x))
      : [q, ...quotes];
    setQuotes(next);
    saveQuotes(next);
  };
  const remove = (id: string) => {
    const next = quotes.filter((q) => q.id !== id);
    setQuotes(next);
    saveQuotes(next);
  };
  const quote = "quoteId" in view ? quotes.find((q) => q.id === view.quoteId) : undefined;

  if (!ready) return <div className="loading">Loading product rules…</div>;

  return (
    <div className="app">
      <header className="topbar no-print">
        <button className="brand" onClick={() => setView({ name: "home" })}>Product Configurator</button>
        {quote && view.name !== "home" && (
          <button className="crumb" onClick={() => setView({ name: "quote", quoteId: quote.id })}>
            {quote.customer || "Untitled quote"} · {totalsText(quote)}
          </button>
        )}
      </header>
      <main>
        {view.name === "home" && (
          <Home
            quotes={quotes}
            onOpen={(id) => setView({ name: "quote", quoteId: id })}
            onNew={() => {
              const q = newQuote();
              update(q);
              setView({ name: "pick", quoteId: q.id });
            }}
            onDelete={remove}
          />
        )}
        {view.name === "quote" && quote && (
          <QuoteView
            quote={quote}
            onChange={update}
            onAddUnit={() => setView({ name: "pick", quoteId: quote.id })}
            onEditUnit={(u) => setView({ name: "configure", quoteId: quote.id, unit: u, isNew: false })}
          />
        )}
        {view.name === "pick" && quote && (
          <ProductPicker
            defaultRegion={quote.units.length ? cachedProduct(quote.units[quote.units.length - 1].product)?.regions[quote.units[quote.units.length - 1].region].name : undefined}
            onCancel={() => setView(quote.units.length ? { name: "quote", quoteId: quote.id } : { name: "home" })}
            onPick={(product, region) =>
              setView({ name: "configure", quoteId: quote.id, isNew: true, unit: { id: uid(), product, region, quantity: 1, answers: [], label: "" } })
            }
          />
        )}
        {view.name === "configure" && quote && (
          <Configure
            model={cachedProduct(view.unit.product)!}
            unit={view.unit}
            unitNo={view.isNew ? quote.units.length + 1 : quote.units.findIndex((u) => u.id === view.unit.id) + 1}
            onCancel={() => setView(quote.units.length ? { name: "quote", quoteId: quote.id } : { name: "pick", quoteId: quote.id })}
            onSave={(u) => {
              const units = view.isNew ? [...quote.units, u] : quote.units.map((x) => (x.id === u.id ? u : x));
              update({ ...quote, units });
              setView({ name: "quote", quoteId: quote.id });
            }}
          />
        )}
      </main>
    </div>
  );
}

function Home(props: { quotes: Quote[]; onOpen: (id: string) => void; onNew: () => void; onDelete: (id: string) => void }) {
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Quotes</h1>
          <p className="muted">Configure products from the dependency workbooks and build a priced quote. Quotes are saved on this device.</p>
        </div>
        <button className="primary big" onClick={props.onNew}>New quote</button>
      </div>
      {props.quotes.length === 0 ? (
        <div className="card empty">
          <h2>No quotes yet</h2>
          <p className="muted">Start a new quote, pick a product line and region, and answer the configuration questions.</p>
        </div>
      ) : (
        <div className="quote-list">
          {props.quotes.map((q) => (
            <div key={q.id} className="card quote-row">
              <button className="quote-open" onClick={() => props.onOpen(q.id)}>
                <span className="quote-name">{q.customer || "Untitled quote"}{q.reference && <span className="muted"> · {q.reference}</span>}</span>
                <span className="muted">{q.units.length} unit{q.units.length === 1 ? "" : "s"} · updated {fmtDate(q.updatedAt)}</span>
              </button>
              <span className="quote-total">{totalsText(q)}</span>
              <ConfirmButton label="Delete" onConfirm={() => props.onDelete(q.id)} />
            </div>
          ))}
        </div>
      )}
      <ProductsInfo />
    </div>
  );
}

function ConfirmButton(props: { label: string; onConfirm: () => void }) {
  // Two taps to delete, without blocking browser dialogs.
  const [armed, setArmed] = useState(false);
  useEffect(() => {
    if (!armed) return;
    const t = setTimeout(() => setArmed(false), 3000);
    return () => clearTimeout(t);
  }, [armed]);
  return (
    <button className={`ghost danger ${armed ? "armed" : ""}`} onClick={() => (armed ? props.onConfirm() : setArmed(true))}>
      {armed ? "Tap to confirm" : props.label}
    </button>
  );
}

function ProductsInfo() {
  return (
    <div className="products-info">
      <h3>Loaded product workbooks</h3>
      <div className="product-grid small">
        {productIndex.map((p) => {
          const m = cachedProduct(p.product)!;
          return (
            <div key={p.product} className="card">
              <div className="product-code">{p.product}</div>
              <div className="muted">{p.questions} questions · {p.choices} choices · {p.regions.length} regions</div>
              <div className="muted">Prices effective {p.effectiveStart} to {p.effectiveEnd}</div>
              {expired(m) && <span className="tag warn">price list expired</span>}
              {m.managerName && <div className="muted">Product manager: {m.managerName}</div>}
            </div>
          );
        })}
      </div>
    </div>
  );
}

const PRODUCT_NAMES: Record<string, string> = { SPC: "Single-ply cutting systems", MPC: "Multi-ply cutting systems" };

function ProductPicker(props: { defaultRegion?: string; onPick: (product: string, region: number) => void; onCancel: () => void }) {
  const [product, setProduct] = useState<string | null>(productIndex.length === 1 ? productIndex[0].product : null);
  const model: ProductModel | undefined = product ? cachedProduct(product) : undefined;
  const [region, setRegion] = useState<number>(0);
  useEffect(() => {
    if (!model) return;
    const i = props.defaultRegion ? model.regions.findIndex((r) => r.name === props.defaultRegion) : -1;
    setRegion(i >= 0 ? i : 0);
  }, [model, props.defaultRegion]);

  return (
    <div className="page">
      <div className="page-head">
        <h1>Add a unit</h1>
        <button className="ghost" onClick={props.onCancel}>Cancel</button>
      </div>
      <h3>Product line</h3>
      <div className="product-grid">
        {productIndex.map((p) => (
          <button key={p.product} className={`card product ${product === p.product ? "on" : ""}`} onClick={() => setProduct(p.product)}>
            <span className="product-code">{p.product}</span>
            <span>{PRODUCT_NAMES[p.product] ?? p.product}</span>
            <span className="muted">{p.questions} questions</span>
          </button>
        ))}
      </div>
      {model && (
        <>
          <h3>Sales region and price list</h3>
          <div className="region-grid">
            {model.regions.map((r) => (
              <button key={r.index} className={`chip ${region === r.index ? "on" : ""}`} onClick={() => setRegion(r.index)}>
                {r.name} <span className="muted">{r.currency}</span>
              </button>
            ))}
          </div>
          {expired(model) && (
            <div className="alert soft">This price list was effective {model.effectiveStart} to {model.effectiveEnd}. Prices are shown as they appear in the workbook.</div>
          )}
          <div className="actions">
            <button className="primary big" onClick={() => props.onPick(model.product, region)}>Start configuration</button>
          </div>
        </>
      )}
    </div>
  );
}

function QuoteView(props: { quote: Quote; onChange: (q: Quote) => void; onAddUnit: () => void; onEditUnit: (u: Unit) => void }) {
  const q = props.quote;
  const [proformaOnly, setProformaOnly] = useState(true);
  const [showCodes, setShowCodes] = useState(false);
  const totals = useMemo(() => quoteTotals(q), [q]);
  const setUnits = (units: Unit[]) => props.onChange({ ...q, units });

  const exportCsv = () => {
    const rows = [["Unit", "Product", "Region", "SAP code", "Description", "Qty", "List price", "Extended", "Currency", "On proforma"]];
    q.units.forEach((u, i) => {
      const m = cachedProduct(u.product)!;
      const r = m.regions[u.region];
      for (const l of unitLines(u, i + 1) ?? [])
        rows.push([String(i + 1), u.product, r.name, l.code, l.description, String(l.quantity ?? ""), String(l.listPrice ?? ""), String(l.extended), r.currency, l.onProforma ? "Y" : "N"]);
    });
    const csv = rows.map((r) => r.map((c) => `"${c.replace(/"/g, '""')}"`).join(",")).join("\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
    a.download = `${q.customer || "quote"}-${q.reference || q.id}.csv`;
    a.click();
  };

  return (
    <div className="page quote">
      <div className="page-head">
        <h1 className="print-only">Quotation</h1>
        <div className="quote-fields">
          <label className="field">
            <span>Customer</span>
            <input value={q.customer} placeholder="Customer name" onChange={(e) => props.onChange({ ...q, customer: e.target.value })} />
          </label>
          <label className="field">
            <span>Reference</span>
            <input value={q.reference} placeholder="Opportunity or PO" onChange={(e) => props.onChange({ ...q, reference: e.target.value })} />
          </label>
        </div>
        <div className="toolbar no-print">
          {framed ? (
            <span className="muted small-note">Print and CSV export work when the app runs on its own page.</span>
          ) : (
            <>
              <button className="ghost" onClick={() => window.print()}>Print / PDF</button>
              <button className="ghost" onClick={exportCsv}>Export CSV</button>
            </>
          )}
          <button className="primary" onClick={props.onAddUnit}>Add unit</button>
        </div>
      </div>

      <div className="toggles no-print">
        <label><input type="checkbox" checked={proformaOnly} onChange={(e) => setProformaOnly(e.target.checked)} /> Customer view (hide internal lines)</label>
        <label><input type="checkbox" checked={showCodes} onChange={(e) => setShowCodes(e.target.checked)} /> Show SAP codes</label>
      </div>

      {q.units.length === 0 && <div className="card empty"><p className="muted">No units yet. Add a unit to start.</p></div>}

      {q.units.map((u, i) => {
        const m = cachedProduct(u.product)!;
        const r = m.regions[u.region];
        const lines = unitLines(u, i + 1);
        return (
          <div key={u.id} className="card unit">
            <div className="unit-head">
              <div>
                <div className="eyebrow">Unit {i + 1} · {u.product} · {r.name}</div>
                <h2>{u.label || unitSummary(u)}</h2>
              </div>
              <div className="unit-tools no-print">
                <Stepper value={u.quantity} min={1} onChange={(v) => setUnits(q.units.map((x) => (x.id === u.id ? { ...x, quantity: v } : x)))} />
                <button className="ghost" onClick={() => props.onEditUnit(u)}>Edit</button>
                <button className="ghost" onClick={() => setUnits([...q.units.slice(0, i + 1), { ...u, id: uid(), label: u.label ? `${u.label} (copy)` : "" }, ...q.units.slice(i + 1)])}>Duplicate</button>
                <ConfirmButton label="Remove" onConfirm={() => setUnits(q.units.filter((x) => x.id !== u.id))} />
              </div>
              <div className="print-only">Quantity: {u.quantity}</div>
            </div>
            {lines ? (
              <LinesTable lines={lines} currency={r.currency} proformaOnly={proformaOnly} showCodes={showCodes} />
            ) : (
              <div className="alert">This unit's answers no longer complete the configuration (the workbook may have changed). Tap Edit to finish it.</div>
            )}
          </div>
        );
      })}

      {q.units.length > 0 && (
        <div className="card summary">
          <h2>Quote total</h2>
          {Object.entries(totals.byCurrency).map(([c, v]) => (
            <div key={c} className="summary-total">{formatMoney(v, c)}</div>
          ))}
          {totals.rfq > 0 && <p className="muted">{totals.rfq} item{totals.rfq === 1 ? " is" : "s are"} price on request and not included in the total.</p>}
          {totals.missing > 0 && <p className="warn-text">{totals.missing} item{totals.missing === 1 ? " has" : "s have"} no price for the selected region. Confirm with the product manager.</p>}
        </div>
      )}
    </div>
  );
}
