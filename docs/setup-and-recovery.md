# Installation, updates and recovery

Take a full Home Assistant backup **including Recorder/history** before upgrading or using Import, Undo or device-replacement tools. Back up your ESPHome configuration and preserve the ESP32 NVS data before firmware updates.

## Installing or updating

Current testing release: **1.0.2b12** (beta). There is no published stable release. Recommended firmware pairing: **PalPulse ESPHome 1.1**.

1. In Home Assistant Core 2026.11.1 or newer, open **Settings > Marketplace > Add from link**. Add `https://github.com/iamhasantan/palpulse-homeassistant` if you have not already installed it. If you use HACS instead, add the same repository as a custom integration.
2. Select the 1.0.2b12 prerelease in HACS (enable beta versions or select the version using Redownload if needed). A stable-only Marketplace installer may not offer it. For an existing installation, use the available update rather than deleting and re-creating the integration. Restart Home Assistant afterwards.
3. Open **Settings > Devices & services > PalPulse for Home Assistant**. Add a service using your physical Powerpal BLE MAC address.
4. Check **PalPulse live history status** for current events and completed hourly data before selecting the new statistics under your Energy dashboard.

Marketplace installs require a matching published GitHub release and manifest version. Updates may not appear immediately. The 1.0.2b12 release is published as a prerelease; previous GitHub releases are superseded. Keep existing recovery journals, backups and integration settings when upgrading.

## ESPHome firmware

Use [PalPulse ESPHome 1.1](https://github.com/iamhasantan/palpulse-esphome/releases/tag/1.1) for targeted historical replay, with `history_events: true` and `api.homeassistant_services: true`. The ESPHome device must have **Allow the device to perform Home Assistant actions** enabled. Never run two active BLE bridges against the same meter.

### Acknowledged history (recommended)

Enable `reliable_history: true` in your Powerpal BLE sensor YAML and `custom_services: true` under your existing `api:` block. Use compatible firmware from the companion project.

Home Assistant registers the device's native action, typically named `esphome.<node_name>_palpulse_ack_<meter_hash>`. PalPulse automatically discovers the unique action by calculating the meter-specific hash from the Powerpal MAC. No manual action name is required. Under **PalPulse → Settings**, **Disable automatic history acknowledgements** is unchecked by default; only check it to deliberately opt out. PalPulse also discovers actions that ESPHome registers after startup. If no matching action exists, it warns and continues to look for it. If multiple actions match the same meter, it refuses to guess. You can still use the manual override under Advanced > Debug > Transport and acknowledgements for a special setup. Do not use reliable history on older firmware that lacks the action.

The ESP32 keeps a separate durable acknowledgment cursor. Your old cumulative energy checkpoint is not erased. Acknowledged replay can only retrieve records still in the Powerpal buffer. If the buffer has rolled past the last acknowledged minute, the firmware stops replay rather than making up readings.

### Checking it works

On the PalPulse device's Entities tab, open **PalPulse live history status**. Confirm the last completed hour moves forward. For acknowledged mode, check `last_acknowledged_utc_minute` and `ack_error`. If the action is missing, verify firmware compilation, native API options and the configured service name. Check the Recorder's hourly statistic `palpulse:powerpal_<mac>_energy` in Developer Tools > Statistics.

## Migrating older energy data

Open **PalPulse > Configure > Choose previous energy source** and select the cumulative energy statistic for the **same physical Powerpal meter**. Run **Preview usage history**. It checks the existing hour at cutover and whether the old and new meter states are compatible.

Preview is read-only. Import requires confirmation and a verified Recorder-inclusive backup; Undo also makes a backup. Existing source records are never changed. Incompatible state baselines and missing source statistics are refused. Don't point the migration at an unrelated meter or an arbitrary energy sensor.

## Replacing an ESP32

Keep the meter, pulse calibration and MAC the same. Prefer restoring the compatible NVS checkpoint when possible.

If the old checkpoint cannot be recovered, back up Home Assistant, then use **PalPulse > Configure > Replace an ESP32**. This explicitly allows **one** verified hour within 24 hours to establish the new ESP32's lower raw meter counter. PalPulse continues the saved cumulative Recorder sum. It does not invent electricity consumed during any missing changeover period.

Use this only for an ESP32 replacement, **not** a new physical meter. Confirm the new firmware and event timestamps before arming. It is experimental and should be tested on a non-production system first.

## Costs, gaps and support

Electricity cost calculation uses the tariff configuration active when an hour was queued, where the versioned tariff snapshot is available. A gap in native-minute measurements may leave an unpriced hour, even when the cumulative Powerpal meter proves the kWh. We won't guess time-of-use or capped-free electricity charges. Pending fully observed cost hours are kept for retry after Recorder errors.

An upgrade does not guarantee that historical gaps are fixed. The integration automatically audits missing and recorded settled hours within its seven-day evidence window, requests original native measurements, and repairs independently proven missing or under-recorded energy after a verified Recorder-inclusive backup. It attempts dated cost reconciliation separately. Check **Advanced > Debug > Energy integrity** for native minute counts, corrected kWh, verified rows, backup and cost status. Do not repeat a completed energy repair when only monetary work remains. Conflicting evidence, missing backup destinations, ambiguous tariffs and other protected journals can defer repairs. For an interrupted or larger historical monetary repair, open **PalPulse > Recovery > Self-heal missing electricity costs**, assess the evidence and resume or approve the protected repair. Do not remove the saved journal. If assessment refuses to continue, preserve the backup and report the reason. See the [billing-day guide](day-cost-recalculation.md) for a complete-day preview.

[Open an issue](https://github.com/iamhasantan/palpulse-homeassistant/issues) with your integration version, Home Assistant version, ESPHome firmware commit, anonymised status attributes and relevant logs. Never share pairing codes, cloud credentials or backup files publicly.

### Measurement integrity

Recovery and Advanced > Debug > Measurement integrity flag suspicious original pulse measurements separately from missing history. Check sensor alignment, the physical meter LED, outages and device-meter configuration. A warning is not proof of missing electricity. PalPulse preserves measured values, marks affected totals as suspect and never estimates lost pulses. Notifications are deduplicated per incident; no backup is created by this read-only monitor.
