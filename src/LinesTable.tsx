import { formatMoney, type QuoteLine } from "./engine/engine";

export function LinesTable(props: { lines: QuoteLine[]; currency: string; proformaOnly?: boolean; showCodes?: boolean }) {
  const lines = props.proformaOnly ? props.lines.filter((l) => l.onProforma) : props.lines.filter((l) => l.description !== "None");
  const total = props.lines.reduce((a, l) => a + l.extended, 0);
  return (
    <table className="lines">
      <thead>
        <tr>
          {props.showCodes && <th>SAP code</th>}
          <th>Description</th>
          <th className="num">Qty</th>
          <th className="num">List price</th>
          <th className="num">Extended</th>
        </tr>
      </thead>
      <tbody>
        {lines.map((l, i) => (
          <tr key={i} className={l.onProforma ? "" : "hidden-line"}>
            {props.showCodes && <td className="code">{l.code}</td>}
            <td>
              {l.description}
              {l.priceMissing && <span className="tag warn">no regional price</span>}
              {!l.onProforma && <span className="tag">internal</span>}
            </td>
            <td className="num">{l.quantity ?? ""}</td>
            <td className="num">{l.listPrice === "RFQ" ? <span className="tag rfq">RFQ</span> : l.listPrice != null ? formatMoney(l.listPrice, props.currency) : ""}</td>
            <td className="num">{l.extended ? formatMoney(l.extended, props.currency) : ""}</td>
          </tr>
        ))}
      </tbody>
      <tfoot>
        <tr>
          <td colSpan={props.showCodes ? 4 : 3}>Total</td>
          <td className="num">{formatMoney(total, props.currency)}</td>
        </tr>
      </tfoot>
    </table>
  );
}
