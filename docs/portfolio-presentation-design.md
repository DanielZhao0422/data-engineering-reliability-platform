# Phase 8A portfolio presentation design

Phase 8A is the accepted design baseline. See the [Phase 8C review guide](../portfolio/README.md) for the final local implementation, revised station field recommendations and verification results.

**Decision requested**
Approve a short editorial case study and one connected static demo centered on the two verified analytical releases. The launch scope is a release walkthrough, a ten-series data quality view, and a small browser reliability lab. Keep measurement-level exports and any public repository work behind separate review.

**Engineering baseline**
Phase 7 closed at `2699831` with a clean `main` at the start of this review. The [engineering evaluation](engineering-evaluation.md) is the authority for genuine run metrics and recovery measurements. This design uses that audited record, checked-in implementation and verification code, and local source-contract documents. The private raw captures and backups were independently checked during Phase 7F. Phase 8A uses the recorded result of that inspection.

## A. Research findings and design implications

| Reference | Influence on the design |
| --- | --- |
| Dei’Marlon Scisney’s professional portfolio puts an engineering proposition first and makes real code available a click away. Joseph Machado’s project collection emphasizes version control, reproducible organization and quality checks. | Open with an outcome, then offer a demo and implementation links. Place source and evidence next to the specific decision they substantiate. [The Data Guys portfolio](https://dthedataguy.github.io/the-data-guys-portfolio/) · [Start Data Engineering](https://www.startdataengineering.com/post/data-engineering-projects/) |
| Amazon’s Canadian early-career data engineering description includes schema design, SQL and scripting, ETL, metrics and pipeline troubleshooting. GitLab’s published engineering role framework emphasizes building and operating dependable data infrastructure, testing and collaboration. These examples describe role expectations. | Make schema grain, SQL/Python boundaries, quality, recovery and downstream use visible on the technical path. Give reviewers one example each of design, implementation and diagnosis. [Amazon Canada early-career role](https://www.amazon.jobs/en/jobs/10559101/data-engineer-early-career-2026-can) · [GitLab Data Engineering job family](https://handbook.gitlab.com/job-description-library/marketing/enterprise-data/data-engineer/) |
| Netflix’s data lineage case study moves from goals to architecture, model and implementation challenges. C4 distinguishes context, containers and implementation layers. | Use one labeled end-to-end context view and one optional detailed transaction boundary diagram. Explain why the design fits this project’s workload and resources. [Netflix lineage engineering case study](https://netflixtechblog.com/building-and-scaling-data-lineage-at-netflix-to-improve-data-infrastructure-reliability-and-1a52526a7977) · [C4 diagram levels](https://c4model.com/diagrams) |
| OpenLineage distinguishes datasets, jobs and run events. DataHub uses directional lineage views and drill-down for downstream impact. | Give each trace step an input, a check or decision, an output and a handoff. Keep observed lineage, architectural dependency and publication state distinct. [OpenLineage object model](https://openlineage.io/docs/spec/object-model/) · [DataHub impact analysis](https://docs.datahub.com/docs/act-on-metadata/impact-analysis) |
| Airflow’s grid and graph expose work state and dependencies. Google SRE distinguishes operational signals and uses impact, timeline and corrective action in postmortems. | Show task outcome, warehouse commit and published release as separate states. Use a short “trigger → durable effect → recovery” sequence and place the customer-facing consequence next to it. Avoid always-green uptime indicators. [Airflow UI](https://airflow.apache.org/docs/apache-airflow/stable/ui.html) · [Google SRE monitoring](https://sre.google/sre-book/monitoring-distributed-systems/) · [Example postmortem](https://sre.google/sre-book/example-postmortem/) |
| Bret Victor’s explorable explanations tie a reader’s action to a specific idea. GOV.UK guidance puts key information up front and reserves disclosure widgets for secondary detail. | Let visitors reveal an edge-window comparison or step a failure through its states. Keep findings, denominators and evidence limits visible in the page. Place individual schema details and code excerpts under disclosure. [Explorable Explanations](https://worrydream.com/ExplorableExplanations/) · [GOV.UK content structure](https://guidance.publishing.service.gov.uk/writing-to-gov-uk-standards/writing-guidelines/clear-structure/) · [Details component](https://design-system.service.gov.uk/components/details/) |
| WCAG 2.2 and WAI guidance for complex graphics cover keyboard access, reflow and equivalent descriptions of charts and diagrams. | Pair every visual with readable conclusions and accessible data. Use native controls and design mobile reading order before adding the larger-screen layout. [WCAG 2.2](https://www.w3.org/TR/WCAG22/) · [WAI complex images](https://www.w3.org/WAI/tutorials/images/complex/) |

Use these references for structure and interaction principles. The case study, visual identity, diagrams and interface will be original.

## B. Portfolio differentiators

| What a reviewer should remember | Evidence to show |
| --- | --- |
| A completed source query can still contain missing readings. | The original run covered 900 of 900 eligible daily scopes. Its exact UTC grid contained 86,327 numeric readings in 86,400 expected slots. All 73 missing slots were absent from retained responses. Show both denominators side by side. |
| A retry has a documented outcome and a stable identity. | An offline byte-and-identity-verified replay returned ten existing receipts. Ten replay attempts were recorded with zero new requests and zero new observations. Show the receipt boundary and the unchanged generation. |
| A new upstream commit need not disrupt an analyst’s view. | The release transaction advances a pointer after validation. Both genuine releases remained readable by pin, all ten model payload fingerprints matched their stored inventories, and all 890 comparable full-day rows matched. Show a separate synthetic stale-candidate rejection. |
| Recovery was exercised from retained state. | The separate restore verified two database dumps, raw and evidence volumes, seven backup checksums and logical audit equality. Distinguish same-volume recreation from independent restoration and time only the measured stages. |
| Infrastructure choices fit the workload. | One local PostgreSQL instance, separate warehouse and Airflow databases, immutable Linux storage, and bounded orchestration keep budget and failure boundaries legible. Explain the trade between a full bounded analytical rebuild and the complexity of incremental model-level invalidation. |

Read as a three-project portfolio, the rating project demonstrates decision intelligence and the forecasting project demonstrates predictive and inventory decisions. This project shows how a downstream analysis can receive trustworthy inputs in the first place. Put the UBC Mathematics BSc and individual project ownership in a short author note. Connect to the other projects from a simple portfolio link, subject to owner-supplied URLs. Avoid a stack-logo strip and claims about scale, customers or operational availability.

## C. Positioning and opening copy

**Environmental Data Engineering & Reliability Platform**
*An Automated Incremental Data Platform for Water Monitoring and Analytical Reliability*

> River readings can be missing, arrive late, or change after they are recorded. I built a data platform that keeps a traceable record of what it received, updates a warehouse safely, and publishes a new analytical release only after verification. A bounded USGS evaluation loaded 86,367 observations across ten series and verified that both published releases remained independently readable.

Primary action **Explore the verified refresh**. Secondary action **Read the engineering case study**. Provide a repository link after public code approval. The first screen shows **86,367 warehouse observations**, **100% acquisition-window coverage**, and **99.9155% numeric completeness** with one-line scope definitions. Use “Recorded USGS evaluation” and its dated window beside the metrics. The recruiter path should take under one minute in a first-pass task test. The technical path should allow jump links to schema, code and verification without reading in order.

## D. Case study information architecture

| Section and reader question | Visible story | Technical disclosure |
| --- | --- | --- |
| **The problem** · What can go wrong with a simple append pipeline? | A missing measurement and a failed collection are different events. A retry can double-count rows and a half-built release can mislead a reader. | Define observation, source refresh, HTTP/retrieval, processing/commit and publication clocks. The first source-publication clock remains unknown. |
| **Why USGS** · Why this data? | A real public scientific feed provides regular discharge readings, revisions and a concrete way to inspect time coverage. The ten western Washington series make the evaluation manageable and reproducible. | OGC API v1, primary instantaneous discharge and tested pagination, series identity and half-open UTC normalization of source boundaries. The sample lacks a complete revision or deletion feed. Use bounded re-reads for correctness. [Source acquisition](source-acquisition.md) |
| **Acquire and prove** · Can we reproduce what arrived? | Checked source responses become immutable captures that can be verified offline. Query, observation and publication success have separate meanings. | Page/cursor validation and limits, terminal manifests and hashes, create-only writes and file/directory fsync, verified normalization and exact decimal handling. PostgreSQL reserves requests before HTTP, shares rolling budgets and cooldown, and retains uncertain reservations conservatively. Airflow coordinates intent and retries. [Warehouse handoff](warehouse-handoff.md) · [Orchestration](orchestration.md) |
| **Commit and reconcile** · What happens on a repeat or a change? | A duplicate replay resolves the same receipt. A verified business change creates a version while retaining provenance. Only committed contiguous coverage advances its checkpoint. | Key `(source_system, series_id, event_time)`, typed COPY into staging, warehouse advisory admission, receipt identity and transactional observation/version/lineage writes. Explain distinct missing/null/zero cases and corroboration before a withdrawal. [Warehouse model](warehouse.md) |
| **Build, validate and publish** · What does an analyst see? | dbt builds five outputs from frozen inputs. Verified outputs become a new release in one transaction and readers can pin earlier releases. | Show input snapshot, candidate ownership, tests and output fingerprints, current-generation and expected-pointer checks, receipt/pointer commit, and the released grains. Incremental acquisition and reconciliation feed a full trailing-window analytical rebuild. [Analytics lifecycle](analytics.md) · [Analytical handoff](analytics-handoff.md) |
| **Verify in operation** · What worked, and under what conditions? | Contrast the live bootstrap and refresh, offline replay and pinned comparisons, synthetic faults, and the independent restore. | Airflow LocalExecutor archive/fixture runs versus the one-shot Phase 7 worker. Compare request ledger, warehouse checkpoint, release receipt and raw archive. Include scope and exit status of the Phase 6 gate. [Engineering evaluation](engineering-evaluation.md) |
| **Trade-offs and limits** · What remains uncertain? | Local and bounded operation, provisional source values, no sustained schedule or uptime evidence, and measured recovery stages. | Contrast retained candidate/storage overhead and conservative stale rejection against reproducibility and reader safety. Explain observed resource sizes and local timing only where they illuminate a trade-off. [Local architecture](local-architecture.md) · [Local runtime](local-infrastructure.md) |

The architecture figure should show the source and private runtime boundary, with a single data path from USGS through Python, raw evidence, PostgreSQL reconciliation, frozen dbt inputs, verified publication and pinned reads. Draw Airflow control arrows separately from data movement and show its metadata database. An explicit manual review step connects pinned reads to the static visitor site. In the detailed view, highlight the warehouse commit boundary and the separate publication commit boundary. Keep backup as a parallel operational path.

Select a few short, annotated excerpts for technical readers. For raw durability, show the file fsync, create-only hard link and directory fsync in `put`. For warehouse idempotency, show the receipt lookup before typed staging and the transaction that writes versions, lineage and checkpoint effects. For publication, show the row lock and pointer/receipt commit. Put the PostgreSQL migrations and Airflow DAG one link deeper so the reviewer can follow the complete guarantees. [Raw storage](../src/water_reliability/raw_storage.py) · [Warehouse loader](../src/water_reliability/warehouse/loader.py) · [Warehouse schema](../warehouse/migrations/0001_warehouse.sql) · [Publication code](../src/water_reliability/analytics/release.py) · [Publication schema](../analytics/migrations/0001_publication.sql) · [Airflow DAG](../orchestration/dags/water_pipeline.py)

## E. Interactive demonstration

One demo with ordinary links to three deep-linkable sections. The default screen has a meaningful recorded state. Each interaction answers a question and has a static explanation and table fallback.

### Compare releases · default

- Show Release A and B as two directly labeled 90-day bands. A is `[2026-09-04 00:00, 2026-12-03 00:00)` UTC at generation 900. B is `[2026-09-04 01:00, 2026-12-03 01:00)` UTC at generation 910, epoch 2. Two controls reveal the changed edge hours or the comparable full days. Give the edges a separate one-hour inset with its own scale. Annotate original first day excluded from comparison because the corresponding refreshed day is clipped, and the refreshed last day has no original counterpart.
- One click on **Inspect the refresh** reveals ten receipts, eight new requests, two previously charged captures, and four exact 15-minute timestamps per series in the new hour. The two reused captures are part of the total request ledger. Keep expected slots separate from warehouse observations when explaining the 40 expected slots leaving the start of the window.
- **Inspect the offline replay** steps from ten verified captures to ten existing receipts and ten new attempt records. Display unchanged request ledger, observation count, generation and release pointer during replay. Publication follows in a distinct step. The visitor advances through recorded states.
- The comparison drawer shows 89 overlapping full days × 10 series, 890 matched `discharge_daily` keys, zero payload differences after excluding candidate and generation. It exposes per-model inventory match results for both releases and five original fingerprints preserved from baseline. Avoid using the fingerprint checks to imply that all model contents are identical between releases.

### Inspect data quality and lineage

- Start from the original window’s 900/900 committed scopes and 86,327/86,400 numeric slots. Use one station selector, one accessible daily summary and a list of audited gaps. Default to an audited gap example with an inclusive start and exclusive end. Selecting a gap highlights its audited UTC date and explains what the terminal response, receipt and warehouse grid each established. Underlying source cause is unknown.
- Let a visitor choose an existing valid example separately from the missing-slot example. Walk forward through fixed stages in a linked ordered list. A reviewed genuine trace can include a single event time, one capture/page locator alias, typed value and version, an accepted receipt alias and the affected daily key in a pinned release. Show the daily row as an aggregate this reading contributes to. If field or linkage approval fails, use an explicitly labeled synthetic trace and retain the genuine aggregate evidence on the parent view.
- Teach that a valid observation and an absent expected slot have different evidence. No selected slot receives a fabricated observation, interpolation, or value of zero. Display numbers, symbols and text for “numeric,” “queried but absent” and “unqueried” in the explanatory key. The latter state appears in the lab or explanatory legend when no genuine example exists.

### Test reliability

Use small deterministic state sequences with **Next step** and **Reset**, labeled **Browser simulation**. A separate link describes **Recorded synthetic verification** and names the test. A control is deliberately narrow. Visitors select a verified case and step through its expected effects, rather than configure hypothetical infrastructure.

| First-release scenario | What visitors inspect | Test basis |
| --- | --- | --- |
| Incomplete required acquisition | Some eligible scopes may commit, the failed required scope stays unresolved, the required group cannot freeze, and the prior release remains readable. | [Orchestration scenarios and evidence](orchestration.md#readiness-retry-diagnosis) · [Gate assertions](../orchestration/verification/gate.py) |
| Verified business revision | A newer accepted reading with changed business content preserves the logical key, creates another version and links the decision to its receipt. The published view changes only through a later eligible publication. | [Warehouse verification](warehouse-verification.md) · [Revision assertions](../scripts/warehouse_gate.py) |
| Stale publication candidate | A warehouse commit advances the generation after freeze. The sealed candidate based on the earlier generation is refused. The pointer stays on the earlier release. An eligible rebuild needs a new freeze. | [Analytical verification](analytics-verification.md) · [Stale-candidate assertions](../scripts/analytics_gate.py) |

Show rate limiting, warehouse contention, failed dbt tests and lost acknowledgment as brief evidence records in the case study. Duplicate replay already has stronger genuine evidence in the release walkthrough. No browser action contacts USGS, Airflow, PostgreSQL or a live API, or executes a real dbt build.

## F. Visual direction and conceptual layouts

Use an editorial technical style with an off-white background, ink text, deep teal for a selected release and ochre plus a distinct line style for attention. Choose a system sans-serif and system monospace for identifiers. Use text and small labeled diagrams as the central visuals. Keep narrative lines near 65–75 characters and metric numbers tabular. Desktop uses a narrow navigation column and a wider evidence figure where space permits. Mobile keeps the same reading order with the selected item followed by its detail. Prefer a legible flow diagram over a map, stock image or imitation console.

```text
CASE STUDY                         DEMO
Title and one short paragraph      Compare releases · Data quality · Reliability lab
Explore the verified refresh       Recorded USGS evaluation · fixed window
Observations | coverage | numeric  Release A  [start ========= end)
The problem → selected decisions   Release B   [start ========= end)
Architecture → proof → limits      Show edge hours | Show comparable days
Technical disclosures → code       Selected result, exact values, evidence link
```

Treat the two bands in this sketch as schematic. The actual figure uses a common UTC scale with a separate zoomed edge view. On mobile place the endpoint labels below each band and provide “original,” “refreshed,” and “overlap” as text. Present evidence type near each individual figure or scenario. Avoid reliance on visual badges to communicate provenance.

## G. Static exports and preliminary rights

Estimates below are **uncompressed UTF-8 design budgets**, based on the specified row counts and compact fields. They are not measured outputs. Use aliases in public content, with a private mapping only where needed. Keep engineering metrics out of separate data assets when the same text can serve the page and its fallback.

| Data or evidence | Source and bounded extraction | Use and estimated size | Preliminary eligibility |
| --- | --- | --- | --- |
| **Release, replay and restore summary** | Transcribe audited counts, time bounds, included/excluded keys, fingerprint match flags and selected recovery scope from the [engineering evaluation](engineering-evaluation.md). Check against accepted audit facts. | Core recorded walkthrough and methods. One versioned JSON record, about 3–6 KiB, or embed in HTML if that avoids duplicate copies. | Candidate derived engineering facts. Owner reviews dates, generations, measurement scope and attribution. Release labels A/B and match flags suffice. Keep internal UUIDs, full digests, paths, database coordinates and audit output private. |
| **Station metadata** | Ten retained `series_catalog` rows from original pinned release. Project station display name, optional approved public USGS site identifier/link, station alias and units. No raw metadata. | Selector and explanatory links. About 1–3 KiB. | Conditional on source and field review. Alias-only fallback. Omit coordinates and ancillary metadata in this release. |
| **Daily quality and exact missing intervals** | One original-release `discharge_daily` projection of 900 series-day rows with alias/date, expected/queried/valid counts and short flags. Add 29 half-open intervals from the audited historical grid summary. Group by series or use compact fixed-field rows. | Station/day drill-down, denominators and gap notes. About 20–45 KiB plus 2–4 KiB for gaps. | Conditional on review of derivative data, station linkage and time granularity. Aggregate-only verified fallback. |
| **Sanitized trace** | After approval, one records-only projection from private immutable capture manifest, warehouse lineage/reconciliation evidence, and selected pinned daily row. Verify each link in a read-only audit or from retained evidence. | Trace one observation, approximately 1–3 KiB. | Conditional. Use at most one approved genuine event time, value as a decimal string, logical station reference and locally minted public aliases. Keep raw bytes, source feature UUID, raw-page hash, cursor, receipt ID and private timings/paths private. Use a synthetic trace when review withholds genuine data. |
| **Deterministic reliability cases** | Hand-curated state transitions and assertions from the checked-in synthetic gates and accepted verification summaries. | Three lab sequences, about 3–8 KiB. | Publishable candidate after code and disclosure review. Use explicit recorded-vs-simulated provenance and sanitized fixture values. |
| **Daily discharge aggregates or short observation series** | Optional selected series/day stats from pinned `discharge_daily`, or 96 separately reviewed 15-minute values from a single day and station. A daily mean is the mean of valid samples in the clipped UTC interval. | Deferred. About 5–12 KiB per proposed short series or 30–70 KiB for 900 richer daily records. | Separate approval if added. Preserve provisional status, precision and units, and explain the difference from official USGS daily values. Avoid relying on these for launch. |
| **Performance and recovery timings** | Use a few documented single-run measurements or staged durations from the closeout. | Methods and trade-offs only. Under 1 KiB of page copy for selected numbers. | Owner-approved sanitized derived metrics. No operational dumps, logs, paths, private identifiers or hardware/runtime detail needed. |

**Preliminary rights assessment.** USGS states that USGS-produced data and information are generally U.S. public domain. Its policy distinguishes third-party material and addresses credit and logo use. The provisional disclaimer addresses approval and later revision. Check source/provider credit, any station-specific attribution, and actual `approval_status` from the retained records before clearing depicted fields for a public audience. Attribute data near every genuine chart and in methods. Use wording such as “Source: U.S. Geological Survey, Water Data for the Nation, OGC API v1 continuous discharge. Archived snapshot for the stated UTC period. Provisional values, where indicated, are subject to revision. Derived summaries by the project author.” Use the USGS name in text and omit USGS marks. Source approval and owner publication approval are separate decisions. [USGS copyrights and credits](https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits) · [USGS data disclaimer](https://water.usgs.gov/data/disclaimer.html) · [OGC API documentation](https://api.waterdata.usgs.gov/docs/ogcapi/)

**Extraction contract for a later approved phase.** Pin both approved releases by ID before comparing, and pin the original release for the quality grid. Use the existing repeatable-read viewer/reader path with explicit model, columns and row bounds. The private `water-analytics-v1` export has a 10,000-row/16 MiB bound and includes private metadata. A genuine release’s revision inventory alone exceeds the row cap. Use a bounded projection for needed model rows and fallback to the retained audit for totals. Work privately and write only allowlisted output. The gap audit already uses the exact series/time grid. No warehouse SQL or export was executed in 8A. [Reader and publication safeguards](orchestration-handoff.md#phase-8-static-presentation-interface) · [Audit method](../scripts/phase7e-audit.sql)

Public schema should record version, evidence type, frozen UTC intervals, declared grain, ordered labels, unit and decimal formatting, and a human-readable source note. Validate counts, aliases, uniqueness, no private fields or URLs, null semantics and stable byte output. Preserve original decimal strings where a value is approved. Store a digest of public bundle files separately from the private source-to-alias mapping. Keep a metrics cross-check against the authoritative engineering evaluation.

## H. Presentation technology

| Option | Assessment |
| --- | --- |
| **Semantic HTML, CSS and standard JavaScript modules** | Selected. Three authored pages with a shared stylesheet, semantic elements and small page/section modules. Use CSS and browser-native drawing for the simple timelines and provide HTML figures/tables. No build, packages, analytics beacons, external fonts or runtime CDN required. |
| GitHub Pages with Jekyll | Viable if repeated pages and Markdown layouts become the major maintenance cost. It adds templating/build behavior while the interactions still require custom scripts. [GitHub Pages and Jekyll](https://docs.github.com/en/pages/setting-up-a-github-pages-site-with-jekyll/creating-a-github-pages-site-with-jekyll) |
| Astro static output | Viable for a later multi-case-study site with shared templates and isolated interactive components. It adds Node, a pinned build chain and output validation for a small current site. [Astro islands architecture](https://docs.astro.build/en/concepts/islands/) |
| Client-rendered framework or embedded hosted dashboard | The desired visits need quick static content and small deterministic interactions. Extra client hydration, hosting state, libraries or embedded network dependencies add work without improving the required functions. |

Use relative assets and fragment navigation so the site works at a project subpath. Serve locally with the installed Python standard library on loopback, and keep an offline copy that can be served the same way without internet access. For later publication, GitHub Free supports Pages from public repositories. A dedicated reviewed Pages branch with a root `.nojekyll` and only public static files is the proposed host target. Review GitHub’s usage limits and public repository exposure before configuring it. The engineering stack stays local. [About GitHub Pages](https://docs.github.com/en/pages/getting-started-with-github-pages/what-is-github-pages) · [Publishing sources](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site) · [Pages limits](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits)

## I. Proposed file structure

```text
docs/portfolio-presentation-design.md    Supervisor review and implementation plan
portfolio/
  README.md                             Preview and reproducible build-free checks
  site/
    index.html                          Editorial case study
    demo/index.html                     Release, quality and reliability sections
    methods/index.html                  Evidence definitions, sources and limits
    assets/styles.css
    assets/demo.js                      Page wiring and controlled state changes
    data/                               Approved small JSON projections only
  checks/                              Offline schema, evidence and scope checks
```

Create these implementation paths only in a later approved phase. Stage future exports outside the Git index, then copy only individually reviewed assets to `site/data/`. Recommend a dedicated public repository for Project 3 using a reviewed source snapshot on its main branch and the static bundle as the Pages branch. Review the full exposed tree and any history before using an existing repository instead. Links to reviewed code should resolve to stable commit paths. No remote, branch or site configuration is part of 8A.

## J. Implementation phases and acceptance criteria

| Phase | Work and completion gate |
| --- | --- |
| **8A · Research and design** | Supervisor selects the release-led approach, minimal export tier, and intended publication arrangement. This document is the design deliverable. |
| **8B · Editorial prototype** | Draft the first screen, case study, architecture figure, release comparison and accessible static fallbacks locally. Two representative reader walkthroughs should establish whether a first-pass reader can explain the problem and name one verified outcome in 60 seconds, and whether a technical reader can find the receipt and publication transaction code within two minutes. Record actual observations. |
| **8C · Evidence and interaction** | Review rights and fields before a bounded offline/read-only projection. Verify stable projections against the evidence, build the three demo sections and test their actual invariants. Verify missing slots and incomplete scopes have distinct presentations, replay changes attempts only, the release diff uses exactly the comparable full days, and simulated faults keep the proper committed state. Complete a sanitized-data review even for fallback content. |
| **8D · Local release candidate** | Run accessibility and browser checks, review metrics and all public content, produce a portable bundle, and record known issues and test results. Verify the bundle from a project subpath and verify that network requests stay within its static assets. A code and history review precedes any public repository action. |
| **Publication · separate owner approval** | Confirm authorized repository, branch, rights and attributions, then approve remote creation, push and Pages activation as applicable. Only after authorization, verify Pages URL, relative asset paths and source links from an unauthenticated browser. |

## K. Accessibility, responsive design and browser verification

- Target WCAG 2.2 AA. Verify landmarks, heading order, skip link, visible keyboard focus, explicit form labels, text alternatives, and meaningful focus/order on entering a section via a link. Reserve accessible status messages for the visitor’s actions. Avoid custom tab and drag widgets. Match contrast thresholds and target at least 24 CSS px for applicable controls, aiming for 44 px on touch. [WCAG 2.2](https://www.w3.org/TR/WCAG22/)
- At 320 CSS px, 200% text enlargement and the WCAG reflow zoom scenario, paragraphs and the primary flow should remain usable. Use a contained scroll region only where exact tabular values need it. Provide an accessible vertical timeline/list, labels, and a table that conveys the same chart evidence. Verify empty and selection states, browser back, shared links, reduced motion and forced colors. [W3C reflow](https://www.w3.org/WAI/WCAG22/Understanding/reflow.html) · [WAI complex images](https://www.w3.org/WAI/tutorials/images/complex/)
- Run locally in current Chromium/Edge, Firefox and Safari/WebKit, plus touch on available iOS or Android devices. Record version, viewport, input method and untested combinations. Use actual VoiceOver on Safari or NVDA on Firefox/Chromium where available. Verify with JS disabled that the summary, code links, static comparisons and evidence boundaries remain readable. Test missing or malformed JSON, invalid fragment, direct refresh and keyboard-only progression.
- Use a design budget of 100 KiB uncompressed for the initial HTML/CSS/JS and 200 KiB for all initial/demo assets and data at the core tier, excluding linked external source pages. Load detail data on entry or selection. Record actual cold-load bytes, requests and a throttled-mobile trace during implementation. These are presentation acceptance targets. Keep them separate from local database and recovery timings.

## L. Evidence guardrails, risks and decisions

Use this claim inventory to verify copy, charts, data fixtures and accessible fallbacks before approval. [Authoritative engineering evaluation](engineering-evaluation.md)

| Evidence scope | Approved engineering result to preserve |
| --- | --- |
| Historical grid | 900 of 900 daily scopes, 86,327 of 86,400 numeric observations, 100% acquisition-window coverage, 99.9155% numeric completeness, 73 missing slots in 29 contiguous intervals already absent from retained responses, and zero historical off-grid observations, null measurements or duplicate logical keys. |
| Post-refresh warehouse and requests | 86,367 genuine observations across ten series, 910 committed receipts, 910 durable HTTP 200 ledger entries, 44,705,815 response bytes and zero request-to-receipt discrepancies. The explicit SQL page reconciliation addresses bootstrap receipts. The refresh accounting covers eight new requests and two reused verified captures for 40 of 40 incremental observations. |
| Offline replay and publications | Ten successful receipt replays, zero extra requests or observations, two independently readable releases, ten model payload fingerprint checks against recorded inventories, 890 matched comparable full-day rows with zero differences, and five successful dbt models and 17 passing quality tests per release. |
| Regression and recovery | 120 passing offline regressions in the Windows verification, seven verified backup checksums, independently restored warehouse and Airflow databases, and checked raw and evidence volume archives. Stage timings were measured locally. |

| Risk | Required content or approval decision |
| --- | --- |
| Coverage reads as universal source availability or uptime. | Use “900/900 eligible daily scopes committed” and “86,327/86,400 numeric slots in the original 90-day interval.” Explain the cause and current availability of the 73 missing positions remain unknown. Label HTTP 200 and response bytes as ledger totals for the bounded evaluation. |
| Two releases are read as equal or the dbt build is called incremental. | State original baseline fingerprint preservation, ten recorded inventory matches, 890 comparable daily payload matches and the metadata exclusions. Explain generation changes and that dbt performs a full trailing-window rebuild from frozen inputs. |
| Browser simulated success is presented as a genuine incident. | Use distinct labels for recorded USGS results, recorded synthetic verification, and modeled browser state. Zero genuine business revisions were observed. Sustained live scheduling, uptime and long-run quota were unverified. |
| Phase 6 timeout and recovery scope are obscured. | The full orchestration gate exited 124 during evidence export after accepted scheduler, quota and persistence assertions. Some artifacts were missing or truncated. The export repair has stub evidence and awaits owner-runtime verification. The recovery database audit covered post-refresh state and the specialized raw audit verified 900 historical manifests. Report measured stages, without aggregate RTO/RPO claims. |
| Presentation assets inadvertently expose private evidence or confuse tests with production data. | Maintain a field allowlist and deny raw bodies, local paths, operational IDs, credentials, journals, dumps and backups. Review provenance, representations, site metadata, source links and public branch/history. Record genuine release verification as five models and 17 tests per release, and the **120** offline regressions specifically as final Windows verification. |

Approval needed for the release-led design, the genuine projection tier and aliases, any public code snapshot and license choices, links to the other portfolio projects, and external publication. Proceed with the aggregate and synthetic fallbacks if genuine station linkage or trace fields are withheld. Code/rights approval and availability of Mac/iOS tooling affect later verification, with any gaps recorded on the release candidate.

## M. Deviations from the preliminary concepts

| Concept | Decision and rationale |
| --- | --- |
| A · Data quality observatory | Retain station/day coverage and numeric completeness drill-down for all ten series if approved. Defer a full discharge browser and map. The narrower question makes verified evidence and missing data central and reduces export surface. |
| B · Pipeline architecture explorer | Integrate a static architecture map and one stepped lineage example into the story. A single traced contribution is easier to follow and vet than a free-form graph or general record browser. |
| C · Release comparison and lineage | Make this the demo entry. It ties real acquisition, receipt replay, versioned releases and stable outputs to one visible change using a compact dataset. Expose fingerprint verification by default as counts and statuses. |
| D · Interactive reliability lab | Use three anchored scenarios and contextual links to additional tests. A small state stepper keeps the failure, prior committed state and recovery condition inspectable and reproducible. |

**Recommendation for supervisor approval**
Approve the release-led case study, the connected three-view demo and the build-free static stack. Authorize a local editorial prototype next. Treat any genuine export and external publication as separate decisions.
