# Product Configurator (web app)

An iPad-friendly web app for configuring and quoting complex products, driven by the same Excel dependency
workbooks as the original Engine.xls (2004). The Excel workbooks stay the source of truth for rules,
descriptions and prices.

## How it fits together

```
workbooks/*.xls ──(tools/import_workbooks.py)──> src/data/products/*.json ──> TypeScript engine ──> React app
                                                         ▲
tools/reference_engine.py (Python port of Engine.xls) ───┘   also generates test fixtures
```

- `tools/reference_engine.py` – the Python port of Engine.xls (copied from the earlier Open WebUI project).
  It compiles workbooks and is the reference the TypeScript engine is tested against.
- `tools/import_workbooks.py` – compiles every `<PRODUCT>-Product Configurator.xls` into JSON for the app.
- `src/engine/` – TypeScript port of the engine: Ask If evaluation, answer validation, quote lines.
  Runs in the browser, so the app works offline.
- `src/` – React app: quotes, product and region picker, question-by-question configuration with a running
  price, change any earlier answer, multiple units per quote, customer view vs internal lines, print/PDF, CSV.
- `tests/equivalence.test.ts` – replays random configurations from the Python engine through the TypeScript
  engine and requires identical quote lines and totals.

## Commands

```
pip3 install xlrd openpyxl          # for the importer
npm install
npm run import                      # workbooks/*.xls -> src/data/products/*.json
npm run fixtures                    # 1,000 random configurations per product from the Python engine
npm test                            # equivalence test
npm run dev                         # local dev server (open on the iPad via your machine's IP)
npm run build                       # static site in dist/ (deploy anywhere; offline via service worker)
npm run build:single                # one self-contained HTML file in dist-single/
```

## Offline use on the iPad

The app is built to run with no connection at customer sites:

- `npm run build` writes `dist/sw.js`, a service worker that precaches every file of the app (code, styles,
  icons and all product rules), versioned by a hash of their contents.
- Open the site once with a connection, then on the iPad tap Share > Add to Home Screen and launch it from
  the Home Screen. From then on it opens and runs fully offline: configure, quote, print/PDF, CSV export.
- Quotes are saved on the device (localStorage, persistent storage requested). Home > Offline use has
  Back up quotes (JSON file) and Restore from backup (merges by quote, newest wins).
- When a new version is deployed, the app downloads it in the background the next time it is online and shows
  "Update ready · Reload" in the top bar. Nothing changes mid-quote unless the user taps it.
- Offline support needs https (or localhost). It is turned off inside sandboxed preview frames.

## Hosting

`dist/` is a static site: any static host with https works. The build does not need Python, because
`src/data/products/*.json` is committed; re-run `npm run import` only when a workbook changes.
Build command `npm run build`, output folder `dist`. Because the workbooks hold internal pricing, put the site
behind sign-in (for example Cloudflare Pages with Cloudflare Access). Sign-in is only needed when online;
the installed app keeps working offline.

## Adding or updating a product

Drop the workbook into `workbooks/`, run `npm run import`, then `npm run fixtures && npm test`.
The importer prints compile errors and warnings from the reference engine.

## Behavior notes

Engine semantics follow the reference engine exactly (see `tools/reference_engine.py` and the earlier
project's CLAUDE.md): questions in sheet order, `,` = OR, `&` = AND, `not`/`~` negates, single-choice
Choose One questions are answered automatically, quantity 0 = not selected, RFQ excluded from totals.

## Roadmap

1. Prototype (this): configure, price, quote, print, fully offline PWA. Quotes stored on the device.
2. Backend: sign-in, shared saved quotes, price books with effective dates, admin workbook upload.
3. Full quoting: charge types (one-time, annual recurring, subscription), services priced by formula,
   maintenance terms and escalators, SaaS, discounts with approval; one-time / ARR / TCV totals.
4. Native iPad app via Capacitor (same code), then CRM and SAP integration.
