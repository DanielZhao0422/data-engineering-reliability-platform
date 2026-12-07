# Phase 8C local portfolio review

The final local presentation uses HTML, CSS, one JavaScript module and a small allowlisted quality dataset. The landing page explains the organizational reliability problem and introduces the six primary technologies. Its motivation section credits the owner’s software development internship at Terrasoft and distinguishes that exposure to water-level monitoring from the independent project’s use of public USGS river discharge data. The presentation directory is the proposed Pages web root.

## Preview

Run from the repository root in PowerShell.

```powershell
.\.conda\python.exe -B -m http.server 8128 --bind 127.0.0.1 --directory portfolio
```

Open [the local case study](http://127.0.0.1:8128/site/). The lab and evidence notes are linked in the header. The `/site/` prefix exercises project-subpath routing. Use Ctrl+C to stop the server. The same command with another Python 3 interpreter works. Preview uses a static file server and has no application backend.

## Files

| Path | Purpose |
| --- | --- |
| [`site/index.html`](site/index.html) | Case study, architecture, release and recovery evidence |
| [`site/demo/index.html`](site/demo/index.html) | Release comparison, ten-series summaries, synthetic trace and five scenarios |
| [`site/methods/index.html`](site/methods/index.html) | Definitions, controlled test evidence and repository source map |
| [`site/assets/site.css`](site/assets/site.css), [`site/assets/demo.mjs`](site/assets/demo.mjs) | Shared responsive design and browser-only interactions |
| [`site/evidence/quality.json`](site/evidence/quality.json) | Allowlisted quality projection for local review |
| [`checks/project_quality.py`](checks/project_quality.py), [`checks/check_site.py`](checks/check_site.py), [`checks/browser.mjs`](checks/browser.mjs) | Read-only projection, site checks and reproducible Chromium verification |

## Data inventory and publication eligibility

Schema 2 reads the retained comprehensive Phase 7 audit via stdin and joins only the display name and eight-digit public station number from the [accepted roster](../docs/source-acquisition.md#accepted-ten-series-roster). It checks all 29 intervals, verifies 73 missing slots and reconciles to 86,327 numeric slots across 86,400 expected. It also checks that no historical gap overlaps the original first hour. The site displays one longest gap per affected station and uses the earliest start as the tie-breaker. Rows are sorted by numeric count, then site number. Only the six selected intervals appear in the output.

| Field or evidence | Source and displayed use | Local treatment and external eligibility |
| --- | --- | --- |
| `schema`, `evidence` | Locally assigned version and recorded historical grid label | Included in JSON. Project-authored and eligible for review with the bundle. |
| `series[].label`, `series[].stationId` | Public USGS site names and site numbers in the accepted roster. River names appear where part of a site name. | Recommend approval. These are factual public catalog fields that identify the audited stations. The site copies only these two identifiers from the roster. |
| `expected`, `numeric`, `intervals` | Project-derived grid counts per station. The site computes missing counts and percentages. | Recommend approval for the documented, bounded snapshot. Counts describe audited coverage and completeness and carry the USGS source attribution. |
| `example.start`, `example.end`, `example.slots` | Six project-derived historical gaps with UTC bounds and counts | Recommend approval as dated research findings with attribution and explicit scope. These are times at which no reading appeared in the retained response. They support no conclusion about present availability or permanent deletion. Review this named linkage and its HTML fallback together. |
| Coordinates, separate river field, internal series identifiers and other station metadata | Station or series records | Omitted. The public site label supplies the river name where useful. These extra fields do not support the case study. |
| Genuine event timestamp, reading, version and receipt-to-page linkage | Raw capture, logical warehouse data and pin | Keep out of the public release. Existing source authorization does not establish clearance for the combined raw-to-warehouse lineage record. The synthetic trace covers the same teaching objective without that linkage. |
| Capture bodies, publication and receipt IDs, credentials, journals, private paths, backups and infrastructure details | Private run and infrastructure evidence | Excluded from the static payload. The site displays public-facing aggregate release labels, generation and epoch only. |
| Engineering aggregates and single-run recovery results | Accepted engineering evaluation | Included as authored HTML with denominators, scope notes and caveats. Subject to owner review of the public bundle. |
| Synthetic cases | Checked-in gate assertions and accepted test reports | Included as authored HTML. Recorded tests and browser simulations are labeled separately. |

USGS identifies monitoring location names and identifiers as public catalog information. Its general policy treats USGS-produced information as U.S. public domain, distinguishes third-party material and requests credit. Its furnished-record guidance recognizes that records supplied by cooperators can appear in the database. None of the reviewed guidance identifies a special restriction on the public names or site numbers, or on publishing the project’s own coverage calculations. The site attributes the snapshot to the U.S. Geological Survey, Water Data for the Nation, OGC API v1 continuous discharge, and includes the provisional-data caveat. It contains no agency marks, station photographs or discharge measurements from the source. Before external release, approve the named projection and verify any required cooperator acknowledgement on the retained source documentation. [USGS copyrights and credits](https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits) · [Water Data for the Nation](https://waterdata.usgs.gov/) · [Furnished-record guidance](https://ca.water.usgs.gov/FERC/documents/WRD2016.04FurnishedRecordsMemo.pdf) · [USGS data disclaimer](https://water.usgs.gov/data/disclaimer.html)

Reproduce the projection using the private audit filename from the Phase 7 evidence inventory. Set `$retainedAudit` to its existing absolute WSL path. The command compares the retained input-derived projection against the checked-in candidate bytes without writing either file. The stored asset and HTML fallback are both in scope for disclosure review.

```powershell
wsl.exe --exec bash -o pipefail -c 'python3 -B portfolio/checks/project_quality.py < "$1" | diff --strip-trailing-cr - portfolio/site/evidence/quality.json' _ $retainedAudit
```

## Evidence reconciliation

- The original 90-day scope has 900 committed daily receipts and 100% acquisition-window coverage. Numeric completeness is 86,327 of 86,400 expected slots, or 99.9155%. The site pairs those metrics and describes the 73 absent slots without asserting their cause.
- Post-refresh warehouse totals are 86,367 observations and 910 receipts. The ledger holds 910 HTTP 200 entries totaling 44,705,815 response bytes. The workshop labels generation 900 / epoch 1 and generation 910 / epoch 2, with last-hour acquisition, replay, and promotion as distinct events.
- The retained gap audit confirms no missing slots in the original first hour. The refresh grid audit confirms 40 of 40 numeric readings in the new hour. The original window has 86,327 numeric readings, the shared span has 86,287, and replacing the oldest 40 with the newest 40 gives 86,327 in the refreshed window. The warehouse retains the readings that left the analytical window. The refreshed release was rebuilt in full. The release view also shows two readable pins, five successful models and 17 tests per release, ten inventory matches and 890 equal comparable full-day payloads.
- The failure lab distinguishes the five browser scenarios from their recorded gates and preserves zero genuine business revisions. Phase 6 exit 124 and the unverified owner-runtime export repair appear alongside the orchestration assertions.
- The restore summary identifies seven checksums, logical recovery of both databases and the restored-volume comparisons. The specialized raw audit covers 900 historical manifests. Stage timings apply to the measured local execution.

[Authoritative engineering evaluation](../docs/engineering-evaluation.md) · [Quality audit SQL](../scripts/phase7e-audit.sql) · [Historical acquisition](../docs/historical-acquisition.md)

## Engineering source links

- Capture, quota and orchestration. [Acquisition](../src/water_reliability/acquisition.py) · [Raw storage](../src/water_reliability/raw_storage.py) · [Quota](../src/water_reliability/orchestration/quota.py) · [Airflow DAG](../orchestration/dags/water_pipeline.py) · [Orchestration verification](../docs/orchestration.md)
- Warehouse transaction, versioning and lineage. [Schema](../warehouse/migrations/0001_warehouse.sql) · [Loader](../src/water_reliability/warehouse/loader.py) · [Warehouse gate](../scripts/warehouse_gate.py) · [Warehouse handoff](../docs/warehouse-handoff.md)
- Snapshot, quality and release. [Daily model](../analytics/dbt/models/discharge_daily.sql) · [Release transaction](../src/water_reliability/analytics/release.py) · [Analytical gate](../scripts/analytics_gate.py) · [Controlled DAG gate](../orchestration/verification/gate.py)

## Verify locally

```powershell
.\.conda\python.exe -B portfolio/checks/check_site.py
.\.conda\python.exe -m ruff check portfolio/checks
.\.conda\python.exe -m ruff format --check portfolio/checks
node --check portfolio/site/assets/demo.mjs
node --check portfolio/checks/browser.mjs
```

With the preview server running in another terminal, use an installed Chrome and Node with built-in WebSocket support.

```powershell
$chrome = Join-Path $env:ProgramFiles 'Google\Chrome\Application\chrome.exe'
node portfolio/checks/browser.mjs $chrome 'http://127.0.0.1:8128/site/' artifacts/portfolio-8c
```

Phase 8C verified all three routes in Chrome 158 and Edge 158 on Windows at 1440, 768, 390 and 320 CSS px, with touch emulation at the two narrowest widths. The skip link, focus indicator, keyboard release and scenario controls, all ten station selections, lineage disclosures, and all five scenario transitions passed. The Chromium accessibility tree exposed the labeled selectors and polite live region with the active scenario state. Reduced-motion, forced-colors, blocked and malformed data, and JavaScript-disabled fallbacks passed. Normal interactions stayed within the loopback project subpath and produced zero application console errors. Static checks verified relative links, semantic references, contrast pairs and the evidence allowlist. The seven-file web root is 76,940 uncompressed bytes. The initial demo used 53,431 encoded body bytes from the loopback server.

Screenshots are retained in ignored `artifacts/portfolio-8c/`. Pass the installed Edge path to the same script to repeat that check. No Firefox executable was found in the available Windows or WSL environments. Narrator is installed on Windows, but the headless verification session has no interactive assistive-technology audio path. Spoken output, Safari and physical-device behavior remain unverified.

### Reader walkthroughs

| Path | Review observation |
| --- | --- |
| Recruiter | At 390 px, the first viewport contains the purpose, all six technologies, the Terrasoft motivation link and the release walkthrough action. The linked motivation distinguishes the independent experiment. The headline results follow the short run summary. The 30–60-second path is an editorial assessment from the rendered page. It was not timed with independent participants. |
| Technical interviewer | The architecture figure shows stage and runtime boundaries. Engineering disclosures link to controlled test evidence, the exact metric definitions and the source map. The release boundary view separates persisted observations from release membership. The lab keeps recorded synthetic evidence separate from the current simulated state. Source paths on the site are paired with clickable links in this guide while the public code location is pending. |

## Scope and checkpoint

Phase 8C retains the approved design, shows the boundary close-up under the existing refresh control, and uses scenario-specific state diagrams within the existing stepper. The no-script view exposes every step and outcome. Real station names and site numbers replaced aliases using the accepted roster. The synthetic observation trace stays separate from the genuine quality evidence.

Review the named station projection and the duplicate fallback values in `site/demo/index.html` as one unit before staging. The proposed local checkpoint is `Finalize the portfolio case study and reliability lab`, scoped to the presentation files, root README and accepted [Phase 8A design](../docs/portfolio-presentation-design.md). Keep browser profiles, screenshots, retained audit inputs and other private evidence outside this checkpoint. For Phase 9, approve the export fields, cooperator credit where applicable and the exact public repository tree and history or a curated snapshot. Publication, remote creation and pushes require separate authorization.
