# Technical notes

PalPulse receives timestamped Powerpal readings from the ESPHome native API, verifies the meter counters, and publishes completed hourly energy statistics to Home Assistant Recorder.

## Statistics and checkpoints

The energy statistic for a meter is `palpulse:powerpal_<mac>_energy` and the optional monetary statistic is `palpulse:powerpal_<mac>_cost`. The MAC is lower-case without colons. These are external Recorder statistic IDs, not sensor entity IDs.

The ESP32 acknowledgement checkpoint and Home Assistant's completed-hour and monetary checkpoints serve different purposes. A saved or acknowledged minute does not by itself prove that every hourly cost record exists. Verify each layer separately in the PalPulse sidebar.

Acknowledged history requires compatible ESPHome firmware. The Powerpal buffer is finite; historical measurements that have rolled out of the buffer may not be recoverable.

## Electricity accounting

Custom pricing uses configured rates and dated tariff versions. A complete billing day may contain 23, 24 or 25 local hours across daylight-saving transitions. The daily free allowance and supply fee are accounted for using the local billing date.

PalPulse keeps unpriced hours visible if available measurements cannot prove the applicable charge. It does not assign an arbitrary tariff or invent energy. Cost totals are indicative, not retailer invoices.

## Repairing history

In 1.0.2b7, the automatic native audit uses a rolling seven-day evidence ledger and matching ESPHome 1.1b3 range actions to check settled missing and recorded hours. Complete native evidence and coherent anchors can support missing/under-recorded energy repair, including counter deficits. Existing raw states are preserved, missing states can be reconstructed from evidence, and a durable sum offset carries only the verified correction into future statistics. No ESP32 NVS or ACK changes are made. Automatic cost reconciliation is separate and requires sufficient dated pricing and Recorder evidence.

- Use **Recovery** to assess missing charges or **Hourly history** to preview a complete billing day. Detailed Recorder and replay diagnostics are in **Advanced > Debug**.
- Compatible legacy migration sources are available under **Advanced > Migration** and the integration's Configure menu. Match the physical meter and source statistic.
- Protected repairs create a verified Recorder-inclusive backup, retain the original evidence and verify each batch of updated values before recording progress.
- An interrupted protected repair must be resumed from its saved journal. If several older cost journals overlap, the missing-cost assessment may offer a unified recovery after independently verifying the evidence.
- Incomplete monetary recovery can pause new monetary writes while retaining queued jobs. An incomplete native energy correction also guards the live Recorder tail until verified; firmware acquisition and durable evidence retention are separate. Energy and cost repair journals must not overlap unsafely. Do not delete .storage files, edit cumulative cost values directly or reset firmware NVS to clear a warning.

See [installation and recovery](setup-and-recovery.md) and [full-day cost recalculation](day-cost-recalculation.md).

## Optional dashboard template

A native Lovelace template is available at [dashboards/palpulse-control-centre.yaml](../dashboards/palpulse-control-centre.yaml). It is optional; the PalPulse sidebar is installed automatically. If you use the template, replace the meter placeholders and confirm actual entity IDs before saving.

## Development

From the repository root, run:

```sh
python -m compileall -q custom_components tests
python -m unittest discover -s tests -v
node --check custom_components/palpulse/frontend/palpulse-panel.js
node tests/test_sidebar_clicks.cjs
```

GitHub Actions also validates Home Assistant metadata and HACS structure. Mocked tests are not a substitute for end-to-end tests on an actual Recorder database.

The [older development technical notes](development-technical-notes.md) remain available for investigating legacy installations. Their version numbers and menu descriptions are historical; use the current setup guide for new installations.
