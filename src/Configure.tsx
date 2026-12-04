import { useEffect, useMemo, useState } from "react";
import { buildLines, evaluate, formatMoney, isNone, missingPrice } from "./engine/engine";
import type { Answers, Choice, Entry, ProductModel } from "./engine/types";
import type { Unit } from "./store";
import { LinesTable } from "./LinesTable";

type Draft = Record<string, string | number | null | undefined>; // choice id -> value (undefined = not chosen)

const key = (s: string) => s.trim().toLowerCase();

function priceLabel(c: Choice, model: ProductModel, region: number): string | null {
  const p = c.prices[region];
  const cur = model.regions[region].currency;
  if (p > 0) return formatMoney(p, cur) + (c.type === "Number" ? " each" : "");
  if (p < 0) return "RFQ";
  return null;
}

export function Configure(props: {
  model: ProductModel;
  unit: Unit;
  unitNo: number;
  onSave: (u: Unit) => void;
  onCancel: () => void;
}) {
  const { model } = props;
  const [answers, setAnswers] = useState<Answers>(props.unit.answers);
  const [editing, setEditing] = useState<string | null>(null);
  const [quantity, setQuantity] = useState(props.unit.quantity);
  const [label, setLabel] = useState(props.unit.label);
  const region = props.unit.region;
  const reg = model.regions[region];

  const effective = useMemo(
    () => (editing ? answers.filter(([q]) => key(q) !== editing) : answers),
    [answers, editing],
  );
  const res = useMemo(() => evaluate(model, effective), [model, effective]);
  const q = res.question;
  const stored: Entry[] = useMemo(() => {
    if (!q) return [];
    const hit = answers.find(([qid]) => key(qid) === key(q.id));
    return hit ? hit[1] : [];
  }, [q, answers]);

  const [draft, setDraft] = useState<Draft>({});
  useEffect(() => {
    const d: Draft = {};
    if (q) {
      const ids = new Set(res.visible.map((c) => key(c.id)));
      for (const [ref, val] of stored) if (ids.has(key(ref))) d[key(ref)] = val;
    }
    setDraft(d);
  }, [q, stored, res.visible]);

  const partialLines = useMemo(() => buildLines(res.selections, reg, quantity, props.unitNo), [res.selections, reg, quantity, props.unitNo]);
  const runningTotal = partialLines.reduce((a, l) => a + l.extended, 0);
  const laterKept = editing ? answers.length - res.selections.filter((x) => !x.auto).length - 1 : 0;

  const commit = (entries: Entry[]) => {
    if (!q) return;
    const qk = key(q.id);
    const next = answers.filter(([qid]) => key(qid) !== qk);
    const pos = answers.findIndex(([qid]) => key(qid) === qk);
    if (pos >= 0) next.splice(pos, 0, [q.id, entries]);
    else next.push([q.id, entries]);
    setAnswers(next);
    setEditing(null);
  };

  const back = () => {
    const prev = [...res.selections].reverse().find((s) => !s.auto);
    if (prev) setEditing(key(prev.char.id));
  };

  const finish = () => {
    const finalRes = evaluate(model, answers);
    const used = new Set(finalRes.selections.map((s) => key(s.char.id)));
    props.onSave({ ...props.unit, answers: answers.filter(([qid]) => used.has(key(qid))), quantity, label });
  };

  return (
    <div className="configure">
      <aside className="trail">
        <div className="trail-head">
          <div className="eyebrow">{model.product} · {reg.name}</div>
          <div className="running">{formatMoney(runningTotal, reg.currency)}<span> per {quantity > 1 ? `${quantity} units` : "unit"}</span></div>
        </div>
        <ol>
          {res.selections.map((s) => (
            <li key={s.char.id}>
              <button className="trail-item" disabled={s.auto} onClick={() => setEditing(key(s.char.id))} title={s.auto ? "Only one option available" : "Change this answer"}>
                <span className="trail-q">{s.char.question}</span>
                <span className="trail-a">
                  {s.choices.length ? s.choices.map((c) => c.choice.description + (c.value != null ? ` (${c.value})` : "")).join(", ") : "None"}
                  {s.auto && <em> · automatic</em>}
                </span>
              </button>
            </li>
          ))}
          {q && <li className="trail-current">{q.question}</li>}
          {q && laterKept > 0 && <li className="trail-note">{laterKept} later answer{laterKept === 1 ? " is" : "s are"} kept and reused where they still apply.</li>}
        </ol>
      </aside>

      <section className="stage">
        <div className="stage-bar">
          <button className="ghost" onClick={props.onCancel}>Cancel</button>
          <div className="step-count">{q ? `Question ${res.selections.length + 1}` : "Review"}</div>
          <button className="ghost" onClick={back} disabled={!res.selections.some((s) => !s.auto)}>Back</button>
        </div>

        {q ? (
          <QuestionCard
            key={q.id}
            model={model}
            region={region}
            question={q}
            visible={res.visible}
            draft={draft}
            setDraft={setDraft}
            error={res.error}
            onCommit={commit}
          />
        ) : (
          <div className="card done">
            <h2>Configuration complete</h2>
            <p className="muted">Review the lines below, set the number of identical units, and save it to the quote.</p>
            <div className="row">
              <label className="field">
                <span>Unit label</span>
                <input value={label} placeholder="e.g. Plant 2 cutting room" onChange={(e) => setLabel(e.target.value)} />
              </label>
              <label className="field narrow">
                <span>Units</span>
                <Stepper value={quantity} min={1} onChange={setQuantity} />
              </label>
            </div>
            <LinesTable lines={partialLines} currency={reg.currency} />
            <div className="actions">
              <button className="primary big" onClick={finish}>Save to quote</button>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}

function QuestionCard(props: {
  model: ProductModel;
  region: number;
  question: NonNullable<ReturnType<typeof evaluate>["question"]>;
  visible: Choice[];
  draft: Draft;
  setDraft: (d: Draft) => void;
  error: string | null;
  onCommit: (e: Entry[]) => void;
}) {
  const { question: q, visible, draft, setDraft, model, region } = props;
  const one = q.type === "Choose One";
  const [localError, setLocalError] = useState<string | null>(null);
  const regionName = model.regions[region].name;

  const toggle = (c: Choice) => {
    const k = key(c.id);
    if (one) {
      props.onCommit([[c.id, null]]);
      return;
    }
    const d = { ...draft };
    if (d[k] !== undefined) delete d[k];
    else {
      if (isNone(c)) for (const x of Object.keys(d)) delete d[x];
      else for (const n of visible.filter(isNone)) delete d[key(n.id)];
      d[k] = c.type === "Number" ? 1 : c.type === "Choice" ? null : "";
    }
    setDraft(d);
  };

  const submit = () => {
    const entries: Entry[] = visible.filter((c) => draft[key(c.id)] !== undefined).map((c) => [c.id, draft[key(c.id)] ?? null]);
    for (const c of visible) {
      const v = draft[key(c.id)];
      if (v === undefined) continue;
      if ((c.type === "Text" || c.type === "Date") && String(v).trim() === "") {
        setLocalError(`Enter a value for “${c.description}”.`);
        return;
      }
    }
    setLocalError(null);
    props.onCommit(entries);
  };

  return (
    <div className="card question">
      <div className="eyebrow">{one ? "Choose one" : "Choose any that apply"}</div>
      <h2>{q.question}</h2>
      {q.tip && !q.tip.startsWith("Choose ") && <p className="muted">{q.tip}</p>}
      {(props.error || localError) && <div className="alert">{localError ?? props.error}</div>}
      <div className="choices">
        {visible.map((c) => {
          const k = key(c.id);
          const on = draft[k] !== undefined;
          const price = priceLabel(c, model, region);
          const missing = missingPrice(c, region);
          return (
            <div key={c.id} className={`choice ${on ? "on" : ""}`}>
              <button className="choice-main" onClick={() => toggle(c)} aria-pressed={on}>
                <span className={`mark ${one ? "radio" : "check"}`} aria-hidden />
                <span className="choice-text">
                  <span className="choice-desc">{c.description}</span>
                  {c.tip && <span className="choice-tip">{c.tip}</span>}
                  {missing && <span className="choice-warn">No price listed for {regionName}. Confirm with the product manager.</span>}
                </span>
                {price && <span className={`price ${price === "RFQ" ? "rfq" : ""}`}>{price}</span>}
              </button>
              {on && c.type === "Number" && (
                <div className="choice-input"><span>Quantity</span><Stepper value={Number(draft[k] ?? 0)} min={0} onChange={(v) => setDraft({ ...draft, [k]: v })} /></div>
              )}
              {on && c.type === "Text" && (
                <div className="choice-input"><input autoFocus value={String(draft[k] ?? "")} placeholder="Enter value" onChange={(e) => setDraft({ ...draft, [k]: e.target.value })} /></div>
              )}
              {on && c.type === "Date" && (
                <div className="choice-input"><input type="date" value={String(draft[k] ?? "")} onChange={(e) => setDraft({ ...draft, [k]: e.target.value })} /></div>
              )}
            </div>
          );
        })}
      </div>
      {!one && (
        <div className="actions">
          <span className="muted">{Object.keys(draft).length ? `${Object.keys(draft).length} selected` : "Nothing selected"}</span>
          <button className="primary big" onClick={submit}>Continue</button>
        </div>
      )}
    </div>
  );
}

export function Stepper(props: { value: number; min?: number; onChange: (v: number) => void }) {
  const min = props.min ?? 0;
  return (
    <div className="stepper">
      <button onClick={() => props.onChange(Math.max(min, props.value - 1))} aria-label="Decrease">−</button>
      <input inputMode="numeric" value={props.value} onChange={(e) => {
        const n = parseInt(e.target.value.replace(/\D/g, "") || "0", 10);
        props.onChange(Math.max(min, n));
      }} />
      <button onClick={() => props.onChange(props.value + 1)} aria-label="Increase">+</button>
    </div>
  );
}
