# PalPulse for Home Assistant

<p align="center">
  <img src="custom_components/palpulse/brand/icon.png" alt="PalPulse" width="112">
</p>

<p align="center">Your Powerpal. Your electricity data. All in Home Assistant.</p>

<p align="center">
  <a href="https://github.com/iamhasantan/palpulse-homeassistant/releases/tag/1.0.2b18"><img alt="Current beta 1.0.2b18" src="https://img.shields.io/badge/beta-1.0.2b18-orange"></a>
  <a href="https://github.com/iamhasantan/palpulse-homeassistant/actions/workflows/ci.yml"><img alt="Tests" src="https://github.com/iamhasantan/palpulse-homeassistant/actions/workflows/ci.yml/badge.svg"></a>
  <a href="LICENSE"><img alt="MIT licence" src="https://img.shields.io/badge/licence-MIT-blue"></a>
  <img alt="Home Assistant 2026.11.1 or newer" src="https://img.shields.io/badge/Home%20Assistant-2026.11.1%2B-41BDF5">
</p>

PalPulse connects your Powerpal electricity monitor to Home Assistant through an ESP32 running ESPHome. It records when electricity was actually used, calculates what it cost under your retailer's tariff, and helps recover data after interruptions.

Everything runs locally. There is no separate PalPulse cloud service, subscription or account to set up.

**Current release: 1.0.2b18 (beta).** This diagnostic beta preserves bounded incident context, sampled raw measurement prefixes and optional device identifiers; original energy and costs are never replaced with estimates. There is no currently published stable release. For full native historical recovery, pair it with PalPulse ESPHome 1.1.

## Why we built PalPulse

PalPulse started with a simple frustration: seeing live electricity usage was easy enough, but keeping an accurate, continuous history in Home Assistant was a different story.

A restart, a Bluetooth dropout or a network interruption could leave gaps that needed manual investigation. Electricity plans with free hours, daily caps and different rates made the cost side even more difficult. We wanted to know what our household had actually used and what it had cost without constantly checking whether the data was still right.

Rather than building another live power sensor, we set out to make the history just as important as the latest reading. We wanted an integration that remembers where it left off, can recover what the meter still knows, and is honest about anything it cannot recover.

That is what PalPulse is built around.

## What makes PalPulse different?

| A basic live-reading setup | PalPulse |
| --- | --- |
| Publishes the latest reading as it arrives | Imports timestamped hourly history, including recoverable buffered measurements |
| A connection interruption can leave gaps | Acknowledged history, persistent checkpoints and buffered replay help recover measurements |
| A single electricity rate or separate cost templates | Flat and time-of-use pricing, free electricity allowances, excess rates and supply charges |
| Today's tariff may be applied to older usage | Dated tariff profiles let historical calculations use the rates effective at the time |
| Missing or under-recorded statistics need manual investigation | Automatic seven-day native evidence audits and backup-first repair where independently verifiable |
| Re-importing data can risk duplicate counts | Meter counter continuity checks, duplicate protection and verified Recorder writes |
| Moving to a new integration can leave history behind | Preview, import and undo compatible historical energy and cost statistics |

This compares common live-reading approaches, not every version of every Powerpal integration. Other projects may support some of the same features.

### History that survives interruptions

With compatible PalPulse ESPHome firmware, the ESP32 and Home Assistant keep track of acknowledged measurements. When data is delayed, the firmware can replay records that are still available in the Powerpal buffer. Measurements are attributed to their original time, not simply the time they arrive.

Persistent checkpoints, counter checks and duplicate protection help maintain continuity across restarts. Where the underlying evidence is missing, PalPulse leaves the gap visible rather than inventing usage.

### Electricity costs that reflect your plan

PalPulse supports simple flat rates as well as more complicated electricity contracts:

- Peak, shoulder and off-peak rates, with separate weekday and weekend schedules.
- Free electricity windows, daily free-energy limits and paid excess usage.
- Daily supply charges and dated tariff versions.

Australian plans such as Red Energy Power5 are a good example of why this matters. Electricity can be free for part of the day, but only up to a daily allowance. Once the allowance is used, the excess must be charged at the correct rate. PalPulse lets you enter those terms instead of trying to squeeze the entire plan into one price per kWh.

Actual retailer rates must be entered by the user. Cost figures are estimates, not a replacement for your electricity bill.

### Recovery that takes data integrity seriously

Routine energy and cost retries happen in the background. PalPulse automatically audits recent settled missing and recorded hours against original native evidence, repairs independently proven undercounts after a verified backup, and attempts cost reconciliation using dated tariffs. Interrupted supported repairs resume from saved journals. Open Recovery for progress and Advanced > Diagnostics for technical refusal reasons.

Larger historical corrections use a reviewed plan, a verified Recorder-inclusive backup and a durable journal. Each batch is checked against the saved evidence and read back from Recorder before progress is recorded. If a correction cannot be verified, PalPulse stops rather than forcing an overwrite.

You can preview a complete billing day and recalculate its charges without changing the underlying energy history. Later recorded hourly charges are preserved when their cumulative totals need to be adjusted.

### Built into Home Assistant

The green, theme-aware PalPulse sidebar provides measured overview totals, consumption charts and recovery activity. It brings together Overview, Electricity, Hourly history, Recovery, Backups and Settings. Advanced expands to Migration and Debug. You can export recent hourly data as CSV or use the native Home Assistant Energy dashboard.

Multiple Powerpal meters are supported. PalPulse does not replace unrelated energy sources or dashboards.

### Downloadable troubleshooting diagnostics

Open **PalPulse > Recovery > Measurement integrity > Download diagnostics ZIP** (also available in Advanced > Diagnostics). The selected meter's retained seven-day native readings, replay comparisons, checkpoint telemetry, incident history and hourly Recorder/device statistics are exported locally. Device names are anonymised; credentials, MAC addresses, raw BLE logs and unrelated state are excluded. Usage and costs remain private: review before sharing. No repairs, replays or backups are triggered by downloading.

## Getting started

**Requirements:** Home Assistant Core 2026.11.1 or newer, a compatible Powerpal meter, an ESP32 and the [PalPulse ESPHome component](https://github.com/iamhasantan/palpulse-esphome).

1. In Home Assistant, open **Settings > Marketplace > Add from link** and add `https://github.com/iamhasantan/palpulse-homeassistant`. If you use HACS instead, add the same repository as a custom integration.
2. Select the 1.0.2b18 prerelease (enable beta versions or choose the version in HACS Redownload if needed), install PalPulse and restart Home Assistant. A stable-only installer may not offer this beta.
3. Open **Settings > Devices & services > Add integration**, select **PalPulse for Home Assistant**, and enter the Powerpal BLE MAC address.
4. Configure the ESP32 using the [ESPHome companion project](https://github.com/iamhasantan/palpulse-esphome). Enable native history events and allow the ESPHome device to perform Home Assistant actions.
5. Check that completed hours are appearing in PalPulse before adding its energy statistic to the Home Assistant Energy dashboard.

Do not select both the original ESPHome cumulative sensor and the PalPulse energy statistic for the same grid consumption source. That would count the same electricity twice.

For firmware configuration, updates and migration, follow the [installation and recovery guide](docs/setup-and-recovery.md).

## Where we're going next

The aim is to make PalPulse something you can install, configure and largely forget about.

The current beta automatically retrieves original native evidence, audits recent gaps and undercounts, repairs supported energy discrepancies and attempts verified cost reconciliation. We're working towards a more unified recovery coordinator with broader evidence coverage and less manual intervention. An independent, durable energy and cost ledger is part of that direction, so Recorder can eventually be rebuilt from trusted PalPulse records instead of being the only source of historical evidence.

Other areas on the roadmap include an integrity dashboard with repair history, configurable automatic recovery, smarter retry and backup management, and more testing with real Home Assistant Recorder databases under network outages, restarts and delayed writes.

These are planned improvements, not promises about what the current release can already do. Some historical corrections still require administrator approval, and missing source measurements or ambiguous tariffs may always need human review.

## Upgrading and support

The current beta is **1.0.2b18**, building on the consolidated b7 release. Existing installations can update in place; retain your meter entry, ESP32 NVS data, backups and recovery journals. Make a Home Assistant backup that includes Recorder history before upgrading. Use ESPHome 1.2b2 for additional diagnostic telemetry; 1.1 remains compatible with targeted historical replay. The release is not yet approved for stable use.

PalPulse has automated accounting, recovery and integration validation tests. Production histories and retailer contracts vary, so review the Energy dashboard and compare costs against your actual bill.

- [Release notes and downloads](https://github.com/iamhasantan/palpulse-homeassistant/releases/tag/1.0.2b18)
- [Changelog](CHANGELOG.md)
- [Installation and recovery](docs/setup-and-recovery.md)
- [Full-day cost recalculation](docs/day-cost-recalculation.md)
- [Technical notes](docs/advanced.md)
- [Report a problem or suggest an improvement](https://github.com/iamhasantan/palpulse-homeassistant/issues)

Please include your Home Assistant, PalPulse and ESPHome versions, a description of the issue and relevant anonymised logs when reporting a problem.

PalPulse is an independent community project, not affiliated with Powerpal or Home Assistant. It is licensed under the [MIT licence](LICENSE). Thank you to everyone who has shared their Powerpal protocol research and helped test the integration.

### Update notifications

PalPulse Settings includes **Software updates**: Off, Stable only (default), or Stable + betas. Checks public GitHub release metadata on startup and every six hours, with Check now and release notes. The preference applies to all meters; notifications never install updates or change HACS prerelease settings. Enable prereleases in HACS separately when installing a beta. This monitors the Home Assistant integration, not ESPHome firmware.
