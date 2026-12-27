# Changelog

## 1.0.2b6

Beta preview. Stable remains 1.0.1.

### What's Changed

- Correct the pricing constants import in automatic post-energy-repair cost reconciliation.
- Retry existing completed b5 energy repairs' pending cost work without repeating or discarding the energy repair, backup, or journal.
- Exercise the actual automatic cost worker in regression tests, including disabled pricing and mismatched native evidence.

### Upgrade

Update the HACS integration and restart Home Assistant. Existing repaired energy and pending cost dates remain intact. Cost correction still requires verified dated tariff inputs, original evidence and a verified backup. Keep ESPHome 1.1b3.

## 1.0.2b5

Beta preview. Stable remains 1.0.1.

### What's Changed

- Automatically audit settled recorded hours as well as missing hours using original ESPHome native minute measurements within the seven-day evidence window.
- Restore independently proven missing and under-recorded energy, including counter deficits, after a verified Recorder-inclusive backup. Preserve all existing raw meter states and later hourly increments. Missing row states are reconstructed from surrounding native evidence and the following raw anchor; actual consumption is never estimated.
- Journal original/target Recorder rows and block overlapping live writes while a native repair is incomplete. Verify every batch and resume without double-counting; preserve NVS and ACK cursors.
- Automatically attempt dated tariff reconciliation after energy recovery, only with full pricing evidence and unchanged unrelated billing-day charges. Defer ambiguous data, conflicting counters, unverified backups and competing journals to review.
- Display automatic repair progress and cost status in Hourly history.

### Upgrade

Update the existing HACS integration and restart Home Assistant. Keep ESPHome 1.1b3. Automatic reconciliation is enabled for eligible original evidence; configure Recorder-inclusive backups. This beta needs real-device and Recorder validation.

## 1.0.2b4

Beta preview. Stable remains 1.0.1.

### What's Changed

- Consolidate PR #63's audited meter and cost health, persistent recovery activity, bounded Recorder cost confirmation and duplicate-submission safeguards with current main.
- Include PR #65's historical replay diagnostics, durable native evidence counts and manifest-derived dashboard version/cache key.
- Explain historical gap refusal reasons, per-hour native minute counts and energy, Recorder state/sum movements, implied missing consumption and the unexplained difference. Keep the existing repair eligibility and backup checks unchanged.
- Add regression tests for historical diagnostics, cost confirmation and sidebar health.

### Upgrading

Back up Home Assistant including Recorder, update the existing HACS integration to this beta and restart Home Assistant. Keep ESPHome 1.1b3; no NVS reset, meter recreation or history rewrite is required. Historical recovery remains read-only until explicit backup-first confirmation.

## 1.0.2b3

Beta preview. Not a stable release; real-device validation is required. The previous stable release is 1.0.1.

### What's Changed

- Retain late and skipped native measurements in a durable rolling seven-day historical evidence ledger.
- Automatically request eligible missing native ranges from PalPulse ESPHome 1.1b1 when live acknowledged delivery is caught up.
- Support consecutive missing hourly energy rows when complete original native measurements and surrounding Recorder counters agree. Restore newest eligible hour first using the existing verified backup and resumable journal.
- Refuse conflicting evidence and counter inconsistencies rather than estimating missing consumption. Historical cost repair remains a separate protected operation.
- Add regression coverage for late events, restart persistence and multi-hour gap evidence.

### Upgrading

Requires Home Assistant Core 2026.11.1 or newer. Update the ESPHome component to 1.1b1 for targeted replay. Preserve existing meter entries, checkpoints and repair journals. Historical evidence collection is automatic; applying Recorder corrections still requires administrator confirmation and a verified backup. Recovery of measurements absent from the meter buffer or missing from the firmware cumulative counter is not guaranteed.

## 1.0.2b2

### What's Changed

Includes all 1.0.2b1 dashboard and recovery improvements. The live hourly cost writer now waits for Recorder's committed statistic to become visible, using the same bounded read-back schedule as historical recovery (up to 57.85 seconds of scheduled waits after the queue barrier).

- Submit the cost write only once per attempt, then retry reads instead of writes while the row is absent.
- Confirm the exact hour, cumulative sum and state before advancing the durable cost cursor. Unexpected values stop verification immediately; no conflicting row is overwritten.
- Preserve the pending journal and existing automatic retry if confirmation times out. Ordinary delayed commits that confirm within the wait are not recorded as failures.
- Add regression coverage for delayed visibility, conflicting values, invalid rows and restart recovery after timeout.

Home Assistant Core 2026.11.1 or newer is required. Update in place through HACS and restart Home Assistant. No firmware, tariff or historical data changes are required; the previous beta's recovery activity remains available. This is an optional beta, not a stable release.

## 1.0.2b1

### What's Changed

- The Overview now uses the recent settled Recorder audit to report current meter health. Exact counter recoveries remain visible as lifetime totals, rather than leaving a healthy meter marked as having gaps.
- Cost status distinguishes ongoing retries, current costs, missing mature hours and Recorder conflicts.
- A persistent per-meter cost recovery activity log keeps the last 50 incidents, including first failure, attempt count, error and resolution time.
- Recorder confirmation errors now distinguish missing target rows, unexpected rows and mismatched cumulative costs. The existing five-minute retry, durable checkpoint and no-overwrite safeguards remain in place.

### Testing this beta

This is an optional HACS pre-release for testing the dashboard and cost recovery improvements alongside the separate ESPHome BLE authentication trial. Home Assistant Core 2026.11.1 or newer is required. No ESPHome update is required for these Home Assistant changes.

Back up Home Assistant including Recorder, update the existing integration, restart Home Assistant and refresh the browser. Existing meter settings, statistics and recovery journals are retained. The activity log starts with new incidents; it does not reconstruct earlier failures.

## 1.0.1

Released 15 December 2026.

### What's Changed

This is the first regular release of PalPulse for Home Assistant. It brings together the work from our earlier development builds into one installable version.

#### Energy history you can rely on

- Timestamped hourly Powerpal statistics, cumulative energy tracking and duplicate protection.
- Local ESPHome history delivery with automatically discovered acknowledgements, persistent ESP32 checkpoints and replay of buffered measurements after interruptions.
- Checks for missing and inconsistent Recorder hours, with automatic retries for recoverable energy and cost jobs.

#### Electricity pricing

- Flat and time-of-use tariffs, weekday and weekend schedules, peak, shoulder and off-peak rates, free electricity windows, daily caps, excess rates and daily supply charges.
- Historical tariff profiles with effective dates, so older usage can be priced using the appropriate contract.
- Electricity cost statistics for the Home Assistant Energy dashboard. Costs remain estimates and should be compared with your retailer's bill.

#### Migration and recovery

- Preview and import compatible energy and monetary history from older integrations, with protected undo and migration checks.
- Assess missing electricity costs, recalculate a complete local billing day, and repair supported historical gaps without changing the underlying energy readings.
- Recover overlapping interrupted monetary repairs together when the original values, dated tariffs and meter evidence can be independently verified. Preserve later hourly charges when shifting cumulative totals.
- Verify a Recorder-inclusive backup before protected corrections, archive earlier repair journals and save progress in resumable batches.
- Wait for committed Recorder values before advancing a recovery batch. Delayed database visibility no longer causes an immediate verification failure; unexpected values or a bounded timeout still stop the operation.
- Display verified recovery progress and the last reason a repair stopped.

#### Home Assistant experience

- A dedicated PalPulse sidebar with live health, electricity pricing, hourly history, ESP32 checkpoints, migration, backup controls and CSV export.
- Updated installation, troubleshooting and technical documentation for the regular release.

### Upgrading

Requires **Home Assistant Core 2026.11.1 or newer** and compatible [PalPulse ESPHome firmware](https://github.com/iamhasantan/palpulse-esphome) for acknowledged history and replay.

Update the existing integration and restart Home Assistant. Do not delete or re-create the meter entry, reset ESP32 NVS, or remove active recovery journals. Take a Recorder-inclusive backup before updating. If a historical repair was interrupted, assess and resume the saved operation from Hourly history.

No firmware change is required when upgrading from the latest compatible development build.

### Known limitations

PalPulse can automatically retry routine recording jobs and recover certain verified gaps. Larger protected historical repairs still require administrator confirmation. If source measurements, tariff evidence or backup requirements cannot be verified, the integration may stop a repair for review. Full unattended historical recovery and an independent authoritative ledger are future work.

Automated tests cover accounting, recovery, delayed Recorder visibility and dashboard actions. These do not establish billing accuracy or guarantee recovery of every real-world history.

For the detailed development history, see the [archived development changelog](docs/development-changelog.md).
