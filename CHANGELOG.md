# Changelog

## 1.0.2b18

Beta. Monthly projections no longer require an uninterrupted billing month.

- Add global release notifications in Settings with Off, Stable only (default), and Stable + betas/RCs; check on startup and every six hours, or manually. Persist channel and last notified version, display release notes and an update banner. No automatic installation; HACS remains responsible for updates.

- Estimate a full calendar month's cost using at least seven complete local cost days from this month, excluding incomplete days without treating missing hours as zero.
- When the month has fewer than seven complete days, use complete days from the preceding 30 days, if sufficient, and explicitly label the recent-history estimate.
- Display sample coverage and measurement uncertainty; report the actual number of available complete days when a projection cannot be calculated.
- Actual totals, comparisons, Recorder data, repairs, backups, and firmware remain unchanged. Historical rates and incomplete-day selection may affect projection accuracy.


## 1.0.2b17

Beta. Advisory measurement uncertainty and on-demand Signal Finder.

- Keep valid monthly cost projections and day-on-day comparisons visible, with measurement uncertainty labels. Continue withholding forecasts or comparisons when underlying Recorder evidence is insufficient; no estimated replacement energy.
- Add Diagnostics > Connection > Signal Finder with fresh connected BLE RSSI, approximate one-second updates, rolling 60-second graph and statistics, optional sound and automatic stop on leaving, hiding or after 15 minutes.
- Live Signal Finder requires ESPHome 1.2b3 (older firmware continues normal diagnostics and forecast functionality). No change to energy/cost recording, strict repairs, backups, checkpoint or ACK policies.


## 1.0.2b16

Beta. Diagnostics control centre redesign.

- Replace nested Debug accordions with Summary, Connection, Measurements, Recording, Activity and protected Tools tabs.
- Add evidence-based pipeline status, real sampled BLE RSSI and battery charts with 24-hour and seven-day ranges, selectable incidents and aligned retained native pulse/power charts.
- Add filterable observed activity, permanent anonymised/identified ZIP export, responsive theme-aware layout and preserved deep links to existing guarded actions.
- No synthetic data, energy/cost accounting, NVS or backup changes. Historical Wi-Fi, 30-day general signal history and manually recorded intervention markers are not collected by this release.


## 1.0.2b15

Beta. Incident-focused evidence capture.

- Preserve original native minute and sampled firmware context from 15 minutes before suspected interruptions until 15 minutes after, capped at 12 hours per incident, 12 incidents and 30 days. Missing observations remain missing.
- Support optional ESPHome 1.2b2 battery, RSSI and raw measurement-prefix telemetry. Older firmware remains compatible.
- Add incident duration, device excess totals and explicit opt-in device statistic mapping in diagnostic ZIP schema 2; default remains anonymised.
- Keep measurement alerts and replay comparisons read-only. No estimated energy, accounting, NVS, or backup policy changes.

## 1.0.2b14

Beta. Downloadable troubleshooting evidence.

### What's Changed

- Download a per-meter ZIP from Recovery or Advanced > Debug > Measurement integrity.
- Include native minute pulses and pending counters, historical replay comparisons, incident details, firmware checkpoint samples, delivery counters, ledger and recent Recorder energy/cost and anonymised device statistics.
- Retain additional checkpoint and ACK counters in new telemetry samples. Existing snapshots remain compatible.
- Admin-only, bounded, read-only export, with credential and identifier exclusion, partial read-error reporting and regression tests. Raw BLE logs and unavailable historical telemetry are not included. Review energy usage before sharing.

## 1.0.2b13

Beta. Measurement-path diagnostics.

### What's Changed

- Retain bounded firmware checkpoint samples and correlate suspected interruptions with nearby connection and pulse diagnostics.
- Re-request complete eligible suspect hours after normal recovery work, comparing original native evidence with received replay without treating a match as proof of optical accuracy.
- Show replay and telemetry correlation details, distinguish recent and displayed incident counts, and retain existing notifications and verified repair safeguards.
- Add diagnostic regression tests. ESPHome 1.2b1 provides optional additional telemetry; existing firmware remains compatible. Hardware validation is outstanding.

## 1.0.2b12

Beta. Measurement integrity monitoring.

### What's Changed

- Detect suspicious near-zero pulse intervals from complete five-minute native evidence blocks (at least 30 minutes at or below 30 W after a measured 300 W baseline). Track subsequent return of pulse activity without treating lost measurement as recovered.
- Compare settled native hourly measurements with available top-level Home Assistant Energy device statistics for a sole PalPulse grid import without configured solar, battery or export. Exclude configured child and duplicate meters, require adjacent Recorder sums and flag material excess. Current configuration and device readings are corroborating context, not proof of historical wiring or missing consumption.
- Persist incident history across restarts, merge overlapping evidence and suppress duplicate persistent notifications. Separate measurement quality from missing delivery, recording gaps and automatic repair.
- Mark affected energy and cost totals and hourly records as suspect without changing measured values. Withhold monthly cost projections if the month contains a suspected incident.
- Add Recovery and Advanced > Debug > Measurement integrity views. No estimated consumption, automatic meter-clock adjustment, Recorder correction, additional repair backups or backup-retention changes. Existing verified recovery continues independently.

## 1.0.2b11

Beta. Automatic evidence-based hourly allocation reconciliation.

### What's Changed

- Recognize already-recorded overcounts and undercounts in contiguous native evidence, rather than only adding missing consumption.
- Automatically redistribute energy between hours only when complete original minute measurements, matching native anchor hours on both sides, cumulative raw and Recorder totals, and the live cursor agree across a closed interval. Preserve total energy and existing raw states. No inferred wall-clock offsets or device-based estimates.
- Defer additions when following native evidence is missing or an unresolved overcount may compensate an undercount. Refuse ambiguous, incomplete, conflicting or non-conserving intervals.
- Use the existing coalesced backup-first and resumable journal worker, with dated cost reconciliation after signed energy changes. Report redistributed energy separately from newly recovered energy in Recovery and Debug.
- Keep ESPHome 1.1, calibration, ACK/NVS and backup retention unchanged. A systematic error in the original Powerpal clock requires independent timestamp evidence; this release cannot infer it from appliance consumption.

## 1.0.2b10

Beta for stable-release acceptance testing. Green visual redesign and read-only overview analytics.

### What's Changed

- Match the approved charcoal and electric-green design with a desktop navigation rail, collapsible Advanced menu and mobile navigation. Respect native Home Assistant light/dark surface and text colours.
- Add recorded today/month energy and cost summaries, same-elapsed-hour comparisons, a clearly labelled monthly cost projection only after seven fully recorded billing days, and 24-hour / 7-day / 30-day consumption ranges.
- Use bounded Recorder reads and adjacent cumulative sums; missing, duplicate or reset hours remain unknown and incomplete totals are labelled. Local dates use the configured Home Assistant timezone. Fractional-hour day boundaries are not estimated from UTC-hour statistics.
- Display the configured tariff and scheduled free windows, current system health, and a recovery timeline using actual saved activity. No mock figures, retailer names or firmware versions are hardcoded.
- Keep existing repair buttons, confirmation, backup and journal protections. No accounting writer, firmware or backup retention changes.

## 1.0.2b9

Beta for stable-release acceptance testing. Frontend navigation and documentation only.

### What's Changed

- Simplify everyday navigation to Overview, Electricity, Hourly history, Recovery, Backups and Settings.
- Add a collapsed Advanced menu with Migration and Debug submenus. Flag protected repairs requiring review even while Advanced is collapsed.
- Consolidate recovery activity and user-facing recovery controls; retain detailed native and cost activity in collapsible Debug sections.
- Move migration source settings beside the existing guarded import/resume/undo wizard. Move raw checkpoints, ACK override, Recorder evidence and advanced historical repairs into Debug.
- Keep daily cost recalculation and CSV export in Hourly history, normal tariff and dashboard controls in Electricity, and existing backup controls in Backups.
- Preserve existing confirmation, digest, journal and backup protections. No runtime accounting, firmware, recovery scheduling or backup retention changes.

## 1.0.2b8

Beta for stable-release acceptance testing. No backup retention or deletion policy changes.

### What's Changed

- Group newly discovered native discrepancies for 30 minutes of stable evidence, with a two-hour maximum collection window. Continue the existing incremental audit and resume incomplete protected repairs without waiting for a new collection window.
- Freeze automatic repair inputs with existing per-meter importer and cost-writer locks before backup creation, avoiding stale plans caused by routine live tail advancement. Preserve existing backup verification and original/target comparisons.
- Keep later priced jobs durable while a native-owned monetary journal is incomplete; resume its frozen tail before draining later jobs. Read back cost repair batches with bounded retries rather than treating delayed Recorder visibility as a failed write.
- Persist retry backoff for unchanged failures; independently changed repair evidence can qualify for another attempt. Retain the latest 50 activity records with actual affected hours, missing/undercount classification, measured energy, cost correction where known, reasons and backup references.
- No changes to ESP32 NVS, ACK protocol, backup retention or automatic deletion. Real Recorder acceptance testing remains required.

## 1.0.2b7

**Consolidated beta for stable-release acceptance testing.** This release includes the functionality and fixes from the initial development builds, 1.0.1 and every 1.0.2 beta through b6. Runtime functionality is unchanged from b6. This is the sole supported release for this testing round, not a stable release. Previous GitHub releases have been superseded.

### What's Changed

#### Local energy monitoring and durable delivery

- Local Powerpal BLE monitoring through ESPHome, with live power, timestamped native minute history, completed UTC-hour energy statistics and cumulative kWh for the Home Assistant Energy dashboard.
- Automatic per-meter ACK and replay action discovery, including delayed ESPHome registrations, ambiguity checks and optional advanced overrides. ESP32 checkpoints and acknowledgement cursors survive ordinary restarts and OTA updates.
- FIFO native event processing, independent cost recovery after startup, Recorder-executor reads, bounded write confirmation and durable checkpoints. Retry delayed data without duplicating consumption.
- Counter and timestamp continuity checks, duplicate protection, settled-hour audits, recovery of supported sparse history, and explicit detection of missing or inconsistent data. Resume imports from the saved checkpoint rather than skipping long backlogs.
- Support multiple physical meters and protected replacement of an ESP32 without resetting Recorder totals. Do not use replacement mode for a different physical meter.

#### Automatic historical energy reconciliation

- Maintain a rolling seven-day native-minute evidence ledger, including delayed and skipped data. Automatically request missing and recorded settled hours from compatible ESPHome firmware to detect both missing and under-recorded consumption.
- Collect complete original native minute batches, validate timestamp phase, pulse calibration, surrounding Recorder anchors and the live raw counter. Conflicting or incomplete measurements are never invented.
- Automatically repair independently proven missing and under-recorded energy, including supported counter deficits, following a verified Recorder-inclusive backup. Existing raw meter states are preserved; missing-row states may be reconstructed from the surrounding measured evidence, not represented as independently measured raw counters.
- Carry only the demonstrated energy correction into subsequent cumulative sums, preserving later hourly increments. Update the durable importer offset without modifying firmware NVS or ACK cursors.
- Preserve original and target rows in a resumable journal; verify each batch and block conflicting writes or migrations while an incomplete native repair is protected. Retry without double-counting.
- The native repair dashboard reports original evidence counts, recovered kWh, Recorder state and sum comparisons, discrepancies, corrected hours, verified rows, backup reference and cost status. Unsupported gaps remain visible for review.

#### Electricity pricing and automatic cost reconciliation

- Flat and time-of-use pricing, peak/shoulder/off-peak rates, separate weekday and weekend windows, capped free electricity, excess rates, daily supply charges and dated tariff profiles. Costs are indicative and must be compared with the retailer's bill.
- Allocate tariffs by local billing date, including 23-, 24- and 25-hour daylight-saving days. Apply the daily supply fee once and retain the actual free-energy allowance.
- Publish optional external electricity cost statistics for the native Energy dashboard. Preserve queued cost jobs and retry independently of energy collection.
- Automatically reprice independently supported historical gaps and attempt dated tariff reconciliation after native energy repair. Preserve unrelated hourly charges; defer if energy, original monetary anchors, date-effective tariffs, backups or competing journals cannot be verified.
- Resume pending cost work from completed energy repairs without repeating the energy correction. Includes the b6 runtime pricing-import fix and regression coverage of the actual automatic cost worker.
- Verify live Recorder cost writes using bounded read-only retries (up to 57.85 seconds of scheduled waits after the queue barrier). Submit once per attempt, stop on unexpected values, and advance the durable cursor only after exact state/sum confirmation.
- Persistent cost recovery activity records the last 50 incidents, including retry count, errors and resolution. Overview health uses current unresolved Recorder evidence rather than lifetime recovery counts.

#### Protected historical tools and migration

- Preview, import and undo compatible legacy energy and monetary statistics for the same meter. Preserve source data, verify cutover anchors and require Recorder-inclusive backups for protected changes.
- Assess missing monetary hours separately from contract-wide reconciliation; independently price proven consumption and preserve later hourly charges when cumulative counters are shifted.
- Preview and explicitly approve full-day recalculation and historical contract reconciliation using the actual dated tariff and original Recorder energy. Older dates without reliable pricing remain unsupported.
- Retain verified backups and original/target snapshots, validate migrated state/sum offsets, pin tariff revisions and persist batch progress. Resume interrupted or overlapping cost journals only when independent evidence supports the correction. Archived legacy compatibility paths remain available for supported recovery cases.
- Provide detailed failure stages, changed-energy assessments, stale-preview protection and guarded recovery when the live tail advances. Unknown data stays unknown; do not clear journals or reset counters to force recovery.

#### Home Assistant experience and quality

- Automatically installed PalPulse sidebar with Overview, electricity pricing, Hourly history, migration, ESP32 checkpoint/replay diagnostics, settings and backup controls.
- Live health and historical audit status, actionable refusal reasons, per-hour evidence counts, progress and recovery history, CSV export and optional Lovelace control-centre template.
- Dashboard version and frontend cache key follow the integration manifest.
- Home Assistant and HACS metadata validation, Python accounting and recovery regression tests, JavaScript syntax and sidebar tests, including backup refusal, partial-write resume, duplicate protection, delayed Recorder visibility and native evidence/cost reconciliation.
- Current installation, recovery and technical documentation is aligned with this beta. Detailed previous development and release notes remain in the [archive](docs/development-changelog.md).

### Requirements and upgrading

- **Home Assistant Core 2026.11.1 or newer.**
- **PalPulse ESPHome 1.1b3** is the recommended tested firmware pairing for targeted historical replay. Enable the documented native history and acknowledged-delivery options. Normal metering may work with earlier compatible firmware, but targeted recovery requires a matching range action.
- Create a Home Assistant backup including Recorder before upgrading. In HACS, select the 1.0.2b7 prerelease (enable beta versions or use Redownload/version selection if necessary), update in place, restart Home Assistant and refresh the browser.
- Preserve the meter entry, tariff profiles, existing statistics, backups, Store journals and ESP32 NVS. Do not delete and recreate the integration or reset the firmware.
- Automatic repair is enabled for eligible evidence and still requires verified backups. Full-day and larger unsupported or ambiguous historical repairs remain subject to review and explicit approval.

### Stable-release acceptance

Before promoting this beta, validate normal metering, restart continuity, acknowledged delivery, native replay, automatic energy and cost repair, duplicate replay, backup refusal and interrupted-journal recovery on real Home Assistant Recorder and ESPHome installations. Check historical energy and dated tariff totals against the source evidence. CI alone does not prove billing accuracy or real-device recovery.

No stable release is currently published. Promotion requires explicit approval after acceptance testing.
