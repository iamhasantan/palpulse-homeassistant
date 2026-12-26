# Changelog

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
