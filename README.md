<div align="center">

# CAD Quote

**From CAD files to an ERPNext Quotation, automatically.**

An open-source Frappe / ERPNext app that reads a customer's drawing PDF and STEP model, prices a sheet-metal part or assembly from your own rate card, and creates the Items, BOMs and a reviewable draft Quotation.

Built by [OneBook](https://github.com/OneBook-ERP), ERPNext industry vertical app experts.

[![CI](https://github.com/OneBook-ERP/cad_quote/actions/workflows/ci.yml/badge.svg)](https://github.com/OneBook-ERP/cad_quote/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](license.txt)

</div>

## Why

Fabricators quote from engineering files. Someone opens the drawing, reads the bill of materials, measures cut length and bends, fills a costing sheet and keys a Quotation. It is slow, it is inconsistent, and repeat or revised parts are priced from scratch. CAD Quote does the reading and the arithmetic in the background and leaves the judgement to a person: every derived number carries a confidence, every guess raises a flag, and nothing is sent to the customer without review.

## What it does

- **Reads drawings.** Extracts the bill of materials, part numbers, revisions, material, finished sizes and weights from the PDF text layer (no OCR, no AI service).
- **Measures the 3D model.** Reads STEP solids, matches them to BOM parts by mass, and derives thickness, bends, pierces, cut length, flat blank and an estimated weld length. Optional flat-pattern DXF files give exact cut data.
- **Prices from your rates.** Material, scrap credit, laser, pierce, bend, deburr, setup, weld, pickling, packing, overhead and profit live in one settings page. Prices are produced for several quantity breaks, with setup shared across identical parts.
- **Builds ERPNext records.** One Item per drawing and revision, BOMs with operations and workstations, and one draft Quotation with the quantity-break table and review flags.
- **Handles real life.** Revision awareness (what did we quote for Rev A?), duplicate parts, overrides that survive a re-run, safe re-runs that never duplicate records, and tax templates chosen by company and customer state (GST, via India Compliance).
- **Stays local.** Files are parsed on your own server. Nothing is sent to an outside service.

## How it works

1. Create a **CAD Quote Request** for a customer and attach each assembly's PDF and STEP (and DXF).
2. **Generate** runs a background job and fills the assemblies, parts, prices and review flags.
3. A person reviews, types overrides where needed, and presses **Reprice**.
4. **Create Quotation** builds the Items, BOMs and a draft Quotation.
5. The standard ERPNext flow continues: Quotation → Sales Order → Delivery Note → Sales Invoice.

## Requirements

- Frappe and ERPNext v16, Python 3.14.
- Node and Yarn, as for any bench: the app's `package.json` pins three.js for the Preview tab, and `bench get-app`/`install-app` run `yarn install` and build the assets. After pulling an update that changes `package.json` or `public/js`, run `yarn install` in `apps/cad_quote` and `bench build --app cad_quote`.
- [India Compliance](https://github.com/resilient-tech/india-compliance) for GST handling (the app works without it, but tax selection then compares plain states).
- Bench workers running, because parsing runs on the `long` queue.
- Manufacturing Settings → **Enable Operations & Job Cards** turned on (ERPNext versions that have this setting), because the generated BOMs have operations. CAD Quote never changes it; Create Quotation refuses with "Enable 'Enable Operations & Job Cards' in Manufacturing Settings" until it is on.

## Status

Version 1 targets sheet-metal parts: laser cutting, press-brake bending and TIG-welded assemblies in one material. Pricing was checked against a real customer costing workbook; the accuracy report lives in `cad_quote/engine/accuracy*.py`. See the v1 limits below. Rates shipped in the settings are placeholders: replace them with your own supplier and shop rates before quoting.

## Contributing

Issues and pull requests are welcome. Please run `ruff check .` and the engine tests before you open a pull request; the Frappe tests run in CI. See the Tests section below for the rules that keep test runs from touching real data.

### Install on a site

```bash
bench get-app https://github.com/OneBook-ERP/cad_quote
bench --site <site> install-app cad_quote
bench --site <site> migrate
```

In a pilot-managed bench use `pilot -b <bench> install-app <site> cad_quote` instead.

Install and migrate create the custom fields and seed data (raw-material sheet Items, Workstations, Operations). Both steps are idempotent. They never turn on Manufacturing Settings → Enable Operations & Job Cards; do that yourself (see Requirements). Before the setup wizard has run, the sheet Items are skipped with an Error Log; the next migrate creates them. The custom fields belong to the CAD Quote module, so uninstalling the app removes them. Parsing runs as a background job on the `long` queue, so the bench workers must be running (`pilot -b <bench> start`).

### Settings to fill before first use

Open **CAD Quote Settings** and check the rate card: material, scrap, laser, pierce, bend, deburr, setup, weld, pickling, packing, overhead and profit. These fields are owner decisions:

- **Default HSN Code**: the HSN/SAC code put on the generated Items. On sites whose GST Settings validate HSN codes, the Item/BOM build is refused until this is set, or until the assembly Item Group has one.
- **Tax templates** for the draft Quotation (`cad_quote/builders/taxes.py` `get_tax_decision`; address lookups in `addresses.py`):
  - **In-state Tax Template** (CGST + SGST) and **Out-of-state Tax Template** (IGST). Migrate fills each blank one with the default company's (Global Defaults) single enabled template of tax category In-State / Out-State titled `Output GST In-state…` / `Output GST Out-state…`. It never overwrites a value, skips silently without a default company or without those tax categories, and logs one Error Log when none or several templates match.
  - The location rule compares the company's primary address (an Address marked *Your Company Address*) with the customer address chosen by Accounts Settings → *Determine Address Tax Category From*, as India Compliance does for the place of supply:
    - Billing Address: the customer's primary address (`customer_primary_address`, which may be a Shipping-type address and still wins), else its first billing address. It is written to the Quotation's Customer Address.
    - Shipping Address: the Quotation's shipping address, else the customer's preferred shipping address. It is written to the Quotation's Shipping Address.
  - With India Compliance both addresses must have a GST State (`gst_state`); case and spacing are ignored. Without India Compliance `state` is compared. Same state → In-state, different → Out-of-state. A customer address outside India or with GST category Overseas/SEZ is never guessed (zero-rated under LUT or IGST is the owner's choice).
  - **Fixed tax template (overrides the location rule)**: when set, every draft gets this template.
  - When no template can be chosen (no company address, no customer address, a missing GST State, an export/SEZ customer, a missing branch template, or a template since disabled or of another company), the Quotation gets no new taxes and the request shows `TAX_TEMPLATE_UNDETERMINED` with the reason. With all three fields blank it shows `NO_TAX_TEMPLATE`. A re-run with a different template replaces the tax rows; with the same template, edited tax rows are kept.
  - CAD Quote never sets `place_of_supply` or the company GSTIN. For a GST-registered company India Compliance sets the place of supply only while it is blank, so after an address change a re-run draft can keep a stale place of supply; check it before submitting (owner's call).
  - Settings refuse a changed template that is not an enabled template of the default company, and the same template for both branches.

Rate changes apply to new runs and to **Reprice**. Each request keeps the rates it used in `rate_card_snapshot`.

### Operator workflow

1. **Create** a CAD Quote Request:
   - Pick the Customer (and the Opportunity, if there is one).
   - Quantities are comma separated, e.g. `1,5,10,25,50`. The first one is the quoted quantity.
2. **Upload** each assembly's PDF and STEP (and DXF): drop them anywhere in the form body (not the sidebar or toolbar), on the upload area above the Files table, or click **Upload Files**. Each upload adds one row to the Files table. Files that share an **assembly key** form one assembly:
   - The key is prefilled from the file name on save, and rows are sorted by key, then PDF, STEP, DXF.
   - Each key may have one PDF, one STEP and one DXF. Extension case is ignored; other file types are refused on new rows (rows saved before this rule keep kind Other and are ignored by Generate).
   - A key must not contain `/`, `\` or `..`.
3. **Generate**:
   - The status moves Queued → Processing → Ready for Review or Failed, and the form reloads when the job finishes.
   - Generate rebuilds the assemblies, parts and flags tables, and keeps your overrides.
4. **Review**:
   - Check the colour-coded review flags (red error, orange warn, grey info), the Quantity Breaks summary and the part rows.
   - Type overrides into the `… Override` cells. Blank means the derived value is used; a value wins and is recorded.
   - Saving an override reprices immediately.
   - Weld length is an estimate until you enter a **Weld Override** on the assembly.
5. **Reprice** prices again with the current CAD Quote Settings, without re-reading the files.
6. **Create Quotation** (after a confirm dialog) builds the Items, BOMs and drawing preview images and creates or refreshes the draft Quotation. It needs Quotation create/write, Item create/write and BOM create/submit/cancel permission (System Manager, or Sales User together with Manufacturing User/Item Manager roles):
   - Quotation lines generated from this request are refreshed.
   - Lines you added yourself are kept.
   - The Quotation is never submitted or sent.
   - Line rates share setup across the request's assemblies, so they hold only when all of them are ordered together; the tier table says so.
7. **Open Quotation** and continue in ERPNext as usual.

#### Previews

The **Preview** tab shows each assembly side by side, so the drawing, the model and the BOM can be checked together. Pick an assembly at the top; its drawing number, revision and review flags are listed under it.

- **3D Model** (STEP): drag to rotate, scroll to zoom, right-drag to pan; **Fit**, **Wireframe** and **Reset**. Each BOM part matched to a solid (by mass, or by elimination when it is the one part without a part-sheet weight) has its own colour; further copies of a row with quantity above 1 (solids of equal volume) share that colour; an unmatched solid is grey. Hovering a solid names its part.
- **DXF Drawing** and **Drawing PDF**: drag to pan, scroll or **+**/**−** to zoom, double-click or **Fit** to fit. The PDF has a sheet picker.
- **BOM** under the panels: hovering a row highlights its solids in the 3D model, and the colour swatch matches them.

Each conversion runs in a separate, short-lived Python process (`cad_quote/engine/preview/sandbox.py`): started isolated (`python -I -B`) in an empty temporary directory with a minimal environment, stopped after 25 s wall time, limited to 20 s CPU, 1 MB of written files, 256 open files and, on Linux, 3 GB of address space (macOS does not enforce an address-space limit, so there only the time limits apply). DXF images are never loaded. Results are cached in Redis by the SHA-256 of the file bytes (`preview_cache.py`, `CACHE_VERSION` is bumped whenever a preview's content or shape changes), built once under a lock when several requests ask at the same time, so a second view is instant and a replaced file is converted again; time or memory failures are not cached, so they are tried again. The tab lists the files at once and builds the selected assembly's page count and BOM match only when it is opened. Only files in the request's Files table are shown, only to users who can read the request. Refused with a message in the panel: files above 50 MB (DXF above 20 MB), drawings above 200,000 entities after block references are expanded or with blocks nested deeper than 16 levels, a DXF with nothing in model space (paper-space-only drawings show "nothing to draw"), and models above 300,000 triangles. The tab loads nothing until it is opened, and three.js is loaded only then.

#### Print format

The app ships the Jinja print format **CAD Quote - Quotation** for getting the customer's confirmation of the exact design. Its folder is `cad_quote/cad_quote/print_format/cad_quote___quotation/` (Frappe looks for the `.html` under `frappe.scrub` of the name) and it syncs on migrate. PDFs use the Chrome engine. Layout, as the CA147 sample prints it on two A4 pages (without a letter head both design cards fit on page 1; with the default letter head the second moves to page 2):

- **Header**: company name and address with the quotation number and a Draft or Cancelled badge; with a letter head, the letter head instead, and the number moves into the facts strip unless the letter head already prints it (then only the status shows). Then date, valid till, currency and total; then the customer with billing address, contact and a shipping address when it differs.
- **Designs quoted**: one card per line whose Item has a drawing number: name, drawing number with a revision badge, amount and qty × rate, a shaded isometric 3D view (from the STEP) beside drawing sheet 1 (from the PDF), then item code, material, sheet thickness, quantity and unit rate. Material and thickness are stored on the Quotation line (`cq_material`, `cq_thickness`) when CAD Quote writes it; other lines of drawing Items take the thickness from the Item's BOM. A card never splits across pages.
- Lines without a drawing print in a plain table (**Other items**, or **Items** when there are no cards), so a Quotation not made by CAD Quote prints as a normal quotation.
- **Totals** in ERPNext's order: with a discount on Net Total, total → discount → net total → taxes → grand total; with a discount on Grand Total, total → taxes (before discount) → discount → grand total; then rounding and amount in words. Each non-zero tax row prints; none when there are no taxes. **Quantity breaks** (one row per assembly, one column per quantity, the quoted quantity highlighted); **Terms and conditions**; and **Drawing revision confirmation**: each drawing number and revision with a "Confirmed by customer / Date" line.
- PDF page footer: company, quotation number and page x of y.
- Review flags, the request link and other internal values never print.

To use it, open the Quotation, click **Print** and pick **CAD Quote - Quotation**. Quotation has no per-document print format, so CAD Quote never changes your default; to make it the default for every Quotation, set **Default Print Format** in **Customize Form → Quotation**.

Previews are stored per Quotation, never on the shared Item (Items are shared by drawing and revision across customers). Create Quotation renders an isometric view of the STEP and drawing sheet 1 of the PDF (rendered at 2× and reduced to a 32-colour PNG, about 100-150 KB each) for every assembly, cached in Redis by file content, and attaches them to the Quotation as private Files named `<quotation>-<item code>-isometric.png` and `-sheet.png`, marked with `attached_to_field = cq_preview`. Unchanged content keeps its File; only app-marked Files are replaced or removed (a user's attachment with a similar name is never touched), and Frappe deletes them with the Quotation. Items and `Item.image` are not touched. A rendering failure never stops the Quotation: it raises `PREVIEW_IMAGE_FAILED`, keeps that line's previous previews if it had any, and otherwise the card prints without images. At print time the format reads only the Quotation, its marked Files and the Items; no CAD file is read or converted. A Quotation made before this change prints its cards without images until Create Quotation runs again. The print HTML embeds the images as data URIs, roughly 250 KB per design line.

Printing follows the print view's permission rule (read or print permission, the customer's portal access, or a share-key link), so portal customers and shared links see the images; Guests without a key are refused. Images are read only for a saved Quotation, by its stored copy and lines, after the print permission is checked again on that copy, so a document posted to the print view as JSON (or an unsaved one) prints no images and cannot borrow another Quotation's previews. Your own formats can call the Jinja helpers `get_cad_quote_lines(doc)` and `get_cad_drawing_images(doc, item_code)`.

#### Uploading many files

Select or drop all files at once; they upload one after another. A new, unsaved request accepts them too; save it once the upload finishes (saving is refused while files are uploading) to fill kinds and keys. Uploads are private and attached to the request. A file already in the table is skipped; uploading the same content again still creates a second attachment with the same URL. Types other than PDF, STEP and DXF are skipped with a notice. Uploading is off while the request is Queued or Processing. A saved request saves itself after the upload. If a file fails, the rest of that batch stops; the files that made it get rows, and a message lists the ones to add again. The line above the table counts files, assemblies and kinds, and marks an assembly without a PDF or STEP in amber; it is a hint only, the review flags decide.

Changing, adding or removing a file row after Generate makes the prices stale: the form shows **Files changed since the last Generate**, and Reprice and Create Quotation are refused until you Generate again. Requests generated before this check count as current.

Deleting a row keeps the file in the request's attachments; delete it there if it is not needed. Files uploaded to a new request that is never saved stay attached to its temporary name (`new-cad-quote-request-…`); Frappe's File list shows them.

A few cases behave differently:

- **Error flags** block pricing and quoting. Fix the files and Generate again; Reprice cannot clear error flags.
- **A stuck request.** A request left in Queued or Processing for 15 minutes shows **Generate Again**.
- **Printing.** Print the Quotation with **CAD Quote - Quotation** (see Print format). The Quantity Breaks table also prints with the Standard print format; ERPNext's fixed formats such as Quotation Classic do not show custom fields. Review flags and the request link never print.
- **Overrides from an earlier revision.** Part and weld overrides are not applied to a new revision; the request raises `OVERRIDE_REVISION_CHANGED` instead. Remove them with **Actions → Clear Old Override**.
- **Changing Quantities** on a priced request reprices it on save. Create Quotation refuses prices that are not for the current quantities.
- **A part in two assemblies.** An override typed on any row of a part number applies to all its rows; clear it on every row to remove it. Two different values are refused.
- **Items are shared by drawing and revision.** An existing Item with other geometry stops the build with `ITEM_GEOMETRY_CHANGED`. An Item first built for another customer keeps its name; the Quotation line uses this request's description.
- **BOMs still in use stay active.** A BOM used by another BOM, a Work Order, a Sales Order or another request is kept (`BOM_KEPT`) and the new BOM becomes the default. Only unused BOMs made by CAD Quote are cancelled.

### Review flags

| Code | Severity | Raised by | Meaning |
|---|---|---|---|
| `MISSING_STEP` | error | engine | Assembly has no STEP file, so part inputs cannot be derived. |
| `UNMATCHED_SOLID` | error | engine | A STEP solid matches no BOM part by mass. |
| `UNMATCHED_PART` | error | engine | A BOM part matches no STEP solid. |
| `UNSUPPORTED_BOM_QUANTITY` | error | engine | BOM row quantity is not 1; v1 cannot price it. |
| `UNSUPPORTED_MATERIAL` | error | engine | Part material is not the rate card material. |
| `UNSUPPORTED_GEOMETRY` | error | engine | The solid is not a constant-thickness sheet-metal part. |
| `NON_FINITE_VALUE` | error | engine | A derived value (or the weld estimate) is not a finite number. |
| `COST_INPUT_INVALID` | error | engine | The part inputs cannot be costed (e.g. net weight above the gross blank). |
| `WELD_ESTIMATED` | warn | engine | Weld length is a contact-edge estimate. Enter a weld override and Reprice. |
| `BLANK_ESTIMATED` | warn | engine | Blank length or width is estimated, not measured. |
| `CUT_ESTIMATED` | warn | engine | Cut length is estimated, not measured. |
| `MATCHED_BY_ELIMINATION` | warn | engine | The part had no part-sheet weight and was matched to the one leftover solid. |
| `DUPLICATE_SHARED_SETUP` | warn | engine | Geometrically identical parts share one setup. Confirm they are not mirror/hand parts. |
| `DXF_UNREADABLE` | warn | engine | The DXF could not be read and was ignored. |
| `DXF_NOT_FLAT` | info | engine | The DXF is drawing views, not a flat pattern, and was not used. |
| `WEIGHT_FROM_STEP` | info | engine | No part sheet in the PDF; net weight comes from the STEP volume. |
| `OVERRIDE_APPLIED` | info | request | An override replaced a derived value. Both values are shown. |
| `OVERRIDE_REVISION_CHANGED` | warn | request | Overrides recorded for another revision were not applied. Re-enter them or clear the old ones. |
| `HSN_MISSING` | warn | builder | No Default HSN Code. Set HSN/SAC on the Items before invoicing. |
| `SHEET_ITEM_MISSING` | warn | builder | No raw-material sheet Item exists for a part thickness. |
| `BOM_NOT_DEFAULT` | warn | builder | An Item keeps its hand-made default BOM, so the generated BOM is not the default. |
| `BOM_REPLACED` | warn | builder | A BOM built by another request was replaced. |
| `BOM_KEPT` | info | builder | A changed BOM is still used elsewhere, so it stays active and the new BOM becomes the default. |
| `ITEM_GEOMETRY_CHANGED` | error | builder | An Item of the same drawing and revision exists with other geometry; ask for a new revision or review the Item. |
| `ITEM_SHARED_ACROSS_CUSTOMERS` | warn | builder | The Item was first built for another customer; its name is kept and the line uses this request's description. |
| `PREVIEW_IMAGE_FAILED` | warn | builder | The 3D view or drawing sheet image of an assembly could not be made; the Quotation is built and its print keeps the previous images of that design, or shows none. |
| `NO_TAX_TEMPLATE` | warn | builder | No tax template is configured in Settings at all, so the Quotation taxes were not set. |
| `TAX_TEMPLATE_UNDETERMINED` | warn | builder | The location rule could not choose a template (missing address or GST State, export/SEZ customer, missing or unusable template); the message says which. No taxes were added by CAD Quote. |
| `PREVIOUS_REVISION_QUOTED` | info | builder | Another revision of the drawing was quoted before. Shows that rate and the change. |

Builder flags are dropped on each Reprice and raised again by the next Create Quotation.

### v1 limits

- Sheet metal only (laser cut, press brake, TIG weld), in the one material set in Settings (SS304).
- BOM child quantity must be 1. Anything else is refused with `UNSUPPORTED_BOM_QUANTITY`.
- Weld length is always an estimate (`WELD_ESTIMATED`) until an override is entered.
- Duplicate parts are found by geometry, and mirror/hand parts may look identical. Always check `DUPLICATE_SHARED_SETUP`.
- Files are grouped by assembly key, and a DXF is used only when it is a flat pattern.

### Source of truth (for maintainers and LLMs)

- `cad_quote/engine/` is framework-free and must never import `frappe`. It does the parsing, measurement and pricing:
  - `drawing_pdf.py`: PDF title block, BOM and part sheets.
  - `step_reader.py`: STEP solids and BOM matching.
  - `sheet_metal.py`, `sheet_faces.py`, `sheet_flat.py`: thickness, bends, pierces, cut length and blank.
  - `assembly.py`: duplicates and the weld estimate.
  - `dxf_reader.py`: DXF flat patterns.
  - `costing.py`: rate card pricing and quantity tiers.
  - `pipeline.py`: one assembly end to end.
  - `models.py`: dataclasses, including `Flag`.
  - `preview/`: DXF to SVG, STEP to mesh JSON, PDF page to PNG and the BOM-to-solid match for the Preview tab. The public functions run in the `sandbox.py` child process; the in-process `render_*`/`build_*` functions are for the child and for tests.
- `cad_quote/cad_quote/doctype/cad_quote_request/` is the main object in the Frappe layer:
  - The controller's whitelisted `generate()`, `reprice()`, `create_quotation()` and `clear_stored_override()` are the only server entry points the form (`cad_quote_request.js`) calls.
  - `cad_quote_request_upload.js` (loaded through `doctype_js` in `hooks.py`) is the bulk uploader; it only adds `file` rows, and `files.py` derives kind and assembly key on save and owns the files digest (`has_files_changed`) that marks prices stale.
  - `cad_quote_request_preview.js` (also via `doctype_js`) opens the Preview tab; the viewer itself is `cad_quote/public/js/cad_quote_viewer.bundle.js` and `public/js/cad_quote_viewer/`, loaded with `frappe.require`. Its only server calls are `cad_quote.quote_request.preview.get_preview_manifest`, `get_assembly_summary` and `get_preview` (GET).
  - `cad_quote_request_list.js` sets the status colours.
- `cad_quote/jobs.py` has `run_request`, the background job. It always ends in Ready for Review or Failed and publishes the realtime event `cad_quote_request_update`.
- `cad_quote/quote_request/` holds the request helpers:
  - `files.py`: file rows and assembly keys.
  - `analysis.py`: engine calls.
  - `rows.py`: row mapping and flags.
  - `overrides.py`: the override store, the single owner of overrides across re-runs.
  - `preview.py`: the Preview tab endpoints (permission, Files-table check, size limit); `preview_cache.py`: content-hash cache keys, the build lock and ETag headers.
- `cad_quote/printing/` holds the print side: `images.py` renders the isometric view (`engine/preview/isometric.py`) and sheet 1 (`engine/preview/palette.py` reduces it) and attaches them to the Quotation; `jinja.py` has the print format's Jinja helpers. The format itself is in `cad_quote/cad_quote/print_format/cad_quote___quotation/` (`.json`, `.html`, `.css`).
- `cad_quote/builders/` holds the Item, BOM and Quotation builders:
  - `build.py`, `items.py`, `boms.py`: Items and BOMs.
  - `quotation.py`, `drafts.py`: the draft Quotation.
  - `taxes.py`: tax template choice (fixed template or in-state/out-of-state by address state).
  - `addresses.py`: company and customer address lookup and comparable GST state.
  - `revisions.py`: previous-revision lookup.
  - `rendering.py`: the tier table in `Quotation.cq_tier_table`.
- `cad_quote/setup/` holds the custom fields (`custom_fields.py`) and seed data (`seed.py`). `CAD Quote Settings` is the rate card.
- The engine owns price. Items are non-stock, and BOM row rates and Quotation rates come from the request.

### Tests

Frappe integration tests commit records into the site they run on. Run them only on a development or throwaway site, never on a production site. Create one with `pilot -b <bench> new-site <dev-site>` and `pilot -b <bench> install-app <dev-site> cad_quote`.

```bash
cd apps/cad_quote && ../../env/bin/python -m pytest tests/engine -q
CI=1 pilot -b <bench> frappe --site <dev-site> run-tests --app cad_quote
cd apps/cad_quote && ../../env/bin/ruff check .
```

The engine tests need no site.

Test hygiene rules:

- Every test module in a DocType folder sets `IGNORE_TEST_RECORD_DEPENDENCIES = ERPNEXT_LINK_DEPENDENCIES` (`cad_quote/tests/base.py`). Without it, ERPNext commits `_Test` companies, fiscal years and precision settings into the site.
- Tests create only `CQ-TEST`/`CQTEST` records and delete them, including files on disk.
- Tests never save System Settings, Stock Settings, Fiscal Years or the real CAD Quote Settings; they patch them instead.
- Tests that depend on site data, such as the company address, patch the lookup so they do not change with the site.
- The fingerprint test checks that the dev site keeps its Fiscal Year and Company counts and precision settings after a run. That protects the dev site, but it does not make a production site safe to test on.

### Sample data

`tests/fixtures/ca147` holds the sample drawings (PDF, STEP, DXF) and costing workbook the tests and the accuracy report run against.

### License

MIT, see [license.txt](license.txt).
