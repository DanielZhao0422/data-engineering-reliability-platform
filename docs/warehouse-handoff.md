# Phase 4 PostgreSQL acquisition handoff

Phase 3 provides an offline, file-based interface. The accepted pilot contains two eligible batches for the historical hour beginning 2026-11-15 00:00 UTC. The Phase 4 loader should apply the following contract under the [local admission and transaction design](local-architecture.md#warehouse-and-reconciliation). [Acquisition evidence](source-acquisition.md#accepted-two-series-pilot)

## Inputs and identities

| Artifact | Contract |
| --- | --- |
| `complete.json` | Serialized acquisition contract `usgs-continuous-acquisition-v1`. The suffix supplies the wire version. The internal Python `BatchManifest.schema_version` is 1 and does not appear as a JSON field. Require `source=usgs`, the continuous items endpoint, `status=complete`, `pagination_complete=true`, and null `failure`. |
| Manifest scope | `series` holds `series_id`, `location_id`, `unit`, `parameter`, and `statistic`. `window` holds two UTC endpoints. `request_parameters` holds `f`, integer `limit`, `time_series_id`, and the closed source `datetime` interval. `reason` identifies the planning lane. |
| Manifest identity and accounting | `batch_id` is SHA-256 of UTF-8 `usgs/continuous/<series_id>/<start_utc>/<end_utc>`. It identifies a logical event window across reasons and attempts. `execution_id` identifies an invocation and can recur across its series batches. Calculate `manifest_sha256` over the exact saved bytes. The manifest records `started_utc`, `completed_utc`, `elapsed_seconds`, `first_request`, `requests`, `retries`, `downloaded_bytes`, and `features`. |
| Raw references | Ordered `pages` entries contain `ordinal`, `request`, `file`, `sha256`, `response_bytes`, `feature_count`, `acquired_at`, `source_response_at` (nullable), and `has_next`. Resolve the checked relative body names and corresponding `request-NNN.started.json` and `request-NNN.result.json` under the manifest directory. Original response bodies preserve the source next links. |
| Roster | Resolve the approved `western-wa-discharge-roster-v1` evidence and verify its digest, execution, series tuples, and the referenced monitoring-location and series-metadata bodies. The configured ten IDs and pilot report are linked to `20261203T104331Z-4b57f589f8f6`. The pilot report carries `roster_sha256`; each batch manifest carries its selected series tuple. Register the approved roster digest with the load intent because the manifest has no standalone roster-version field. Preserve raw metadata, including zone-less metadata clocks. |
| `staging/processing.json` | Final processing marker with `contract`, `batch_id`, `execution_id`, `manifest_sha256`, `series_id`, `source`, and `window`. `processing_id` is SHA-256 of those identity fields serialized as sorted, compact Python JSON plus LF (UTF-8, default ASCII escapes). It also supplies `warehouse_eligible`, `counts` (`observations_accepted`, `quarantine`, `right_boundary`, `identical_duplicates`), and each stage file's `bytes` and `sha256`. Store the marker digest on the loader receipt if binding the entire artifact set. |

Call `water_reliability.acquisition.replay_manifest(path)` to revalidate and normalize the immutable manifest, bodies, ordered links and journals without network access. Use its `records`, `rejections`, identity, counts and eligibility or reproduce the portable files with `export_replay(result, folder)`. The command-line equivalent is `python -B -m water_reliability.cli replay <complete.json> --output <private-staging-directory>`. Verify the stored NDJSON against the replay and exact digests before parsing into a transactional client `COPY FROM STDIN` stream.

## Staging schemas

Both NDJSON files contain one UTF-8 JSON object per line, with no header. An empty stream produces a zero-byte file.

| `observations.ndjson` fields | Loader interpretation |
| --- | --- |
| `source_system`, `time_series_id`, `observation_time_utc` | Composite logical key. Load event time as exact UTC `TIMESTAMPTZ`. Verify it falls in `[start,end)`. |
| `source_uuid`, `monitoring_location_id`, `parameter_code`, `statistic_id`, `unit_of_measure` | Retain source UUID and enforce the approved many-to-one dimension joins. Keep source codes as text to preserve leading zeros. |
| `measurement_text`, `measurement`, `present_business_fields` | Original decimal string and canonical decimal string or null, plus the sorted array of present source business fields. Validate the canonical string for exact finite PostgreSQL `NUMERIC` representation before casting. A missing source `value`, explicit null and valid zero are distinct. |
| `approval_status`, `qualifier`, `method_category` | Nullable raw source text. Preserve presence and qualifier contents. |
| `source_modified_at`, `acquired_at` | UTC source refresh (nullable) and application receipt clocks. Source refresh is supporting evidence only. First source publication time is unknown. Record independently measured load and release clocks in their respective phases. |
| `business_hash` | SHA-256 of compact UTF-8 JSON `["usgs-continuous-v1", <present business fields>]`, with sorted keys and unescaped Unicode. Fields are `monitoring_location_id`, `parameter_code`, `statistic_id`, `value` (canonical decimal or null), `unit_of_measure`, `approval_status`, `qualifier`, and `method_category` when present. Compare within the same hash version. UUIDs, event time, original decimal formatting and operational clocks are outside the payload. |
| `sources` | Array of provenance objects. Each records 1-based `page` and `feature`, `page_sha256`, `acquired_at_utc`, `source_uuid`, `value_text`, `source_time_text`, `source_modified_text` and `source_modified_at_utc`. Equivalent duplicates retain every reference. Resolve each reference through the manifest and preserve all corroborated UUIDs. |

Each `rejections.ndjson` row has the same seven identity fields as the processing marker plus `page`, `feature`, `page_sha256`, `acquired_at_utc`, nullable `source_uuid`, and a machine-readable `code`. Rejected conflict groups also include `conflicts` and the source text/clock fields from observation provenance. Resolve the rejected source object through its page and feature ordinal. A right-endpoint observation is valid raw evidence outside this logical window and appears in the boundary count.

## Admission and transactional reconciliation

Admit the batch only under the Phase 4 writer protocol with an approved roster, scope, execution and intent. Require both terminal markers (`complete.json` and `processing.json`), valid checksums and replay, exact identities, supported schemas, an empty rejection artifact, `warehouse_eligible=true`, and successful typed staging and constraint checks. A complete empty read can be valid evidence under these rules. Coverage measures applied complete scope. Observation freshness and suspected absence are separate decisions. The pilot and roster sample reasons must not move a recurring checkpoint or imply continuous history.

| Case | Phase 4 disposition |
| --- | --- |
| Initial insertion | Insert the current fact for a new logical key, preserve source identities and lineage, and establish its initial version. |
| Identical replay | Resolve the existing receipt by the verified scope, execution, manifest digest and processing identity. Return the recorded outcome without new history, coverage or generation effects. Reject an identity collision with different bytes. The logical batch ID alone would collapse distinct rereads. |
| Equal business content in a new acquisition | Retain fresh operational metadata and corroborated references, subject to evidence ordering. Keep the current business revision. |
| Changed business hash | For admissible newer evidence, persist the prior and new business state and clocks, apply one transition per key, and advance its revision in the same transaction. Prevent delayed older evidence from overwriting newer decisions. |
| Conflicting records | Quarantine same-key conflicts and UUID-to-different-key mappings. Defer contradictory or out-of-order evidence for a fresh bounded check. Reject batch coverage when conflicts prevent a validated application. |
| Incomplete acquisition | Retain available bodies and journals with the failure or orphan disposition. Missing, partial, nonterminal or corrupt inputs cannot advance coverage. |
| Quarantined acquisition | Preserve the complete raw evidence and structured rejections for diagnosis. Withhold the affected batch from normal application and coverage until resolved. |
| Potential withdrawal | Record a suspected absence only from an eligible complete reread of the exact half-open scope. Require corroboration from a different complete read or a targeted source check and distinguish retention expiry. Keep a durable reason, prior state and evidence for confirmed withdrawal or reappearance. |

Apply staging, admission decisions, UUID mappings, fact/revision/lineage changes, the durable receipt, applicable contiguous coverage and warehouse generation under the warehouse transaction design. Failed or ambiguous commits require receipt inspection under admission before retry. Do not advance coverage on an uncommitted, invalid or conflicting application, across unresolved contiguous gaps, or from the wrong planning lane. Keep raw acquisition, core apply and downstream publication checkpoints distinct. Phase 4 implements and verifies these database effects.
