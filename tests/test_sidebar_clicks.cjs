/**
 * Browser-free click-path tests. A JS syntax check alone did not detect the
 * original event-handler typo that broke every PalPulse sidebar button.
 */
"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const registrations = new Map();
const effects = {
  navigate: [],
  alerts: [],
  confirms: [],
  service: [],
  webSocket: [],
  downloads: [],
  blobs: [],
};

class FakeHTMLElement {
  attachShadow() {
    const root = {
      innerHTML: "",
      listeners: new Map(),
      addEventListener(name, handler) {
        this.listeners.set(name, handler);
      },
      querySelectorAll(selector) { return selector === "[data-setting]" ? (this.fields || []) : []; },
    };
    this.shadowRoot = root;
    return root;
  }
}
class FakeBlob {
  constructor(parts, options) {
    this.parts = parts;
    this.options = options;
    effects.blobs.push(this);
  }
}
const sandbox = {
  HTMLElement: FakeHTMLElement,
  Blob: FakeBlob,
  URL: {
    createObjectURL() { return "blob:palpulse-test"; },
    revokeObjectURL() {},
  },
  customElements: {
    get(name) { return registrations.get(name); },
    define(name, ctor) { registrations.set(name, ctor); },
  },
  window: {
    location: { assign(url) { effects.navigate.push(url); } },
    confirm(message) {
      effects.confirms.push(message);
      return true;
    },
    alert(message) { effects.alerts.push(message); },
  },
  document: {
    createElement(tag) {
      assert.equal(tag, "a");
      const a = {
        href: "", download: "",
        click() { effects.downloads.push({ href: a.href, name: a.download }); },
      };
      return a;
    },
  },
  setInterval() { return 1; },
  clearInterval() {},
  setTimeout() { return 1; },
  Date,
  Intl,
  atob: value => Buffer.from(value, 'base64').toString('binary'),
  Uint8Array,
  console,
};

const frontendPath = path.resolve(
  __dirname, "../custom_components/palpulse/frontend/palpulse-panel.js"
);
vm.runInNewContext(fs.readFileSync(frontendPath, "utf8"), sandbox, {
  filename: frontendPath,
});
const Panel = registrations.get("palpulse-control-centre");
assert.ok(Panel, "sidebar must register its web component");
const healthPanel = new Panel();
const healthyAudit = {status:"healthy", checked_hours:69, missing_energy_count:0, missing_cost_count:0};
assert.equal(healthPanel.meterHealth({status:"Active With Gaps", sparse_recovered_hours:29}, healthyAudit), "Healthy");
assert.equal(healthPanel.meterHealth({status:"Active"}, {...healthyAudit, missing_energy_count:1}), "Active With Gaps");
assert.equal(healthPanel.meterHealth({status:"No Events"}, healthyAudit), "No Events");
assert.equal(healthPanel.meterHealth({status:"Recorder Error"}, healthyAudit), "Recorder Error");
assert.notEqual(healthPanel.meterHealth({status:"Active With Gaps"}, {status:"unavailable"}), "Healthy");
const currentCost = {enabled:true, last_costed_hour:1794420000, energy_to_cost_lag_hours:0};
assert.equal(healthPanel.costHealth(currentCost, healthyAudit), "Up to date");
assert.equal(healthPanel.costHealth({...currentCost, pending_cost_hours:1, last_error:"not visible"}, healthyAudit), "Recovering");
assert.equal(healthPanel.costHealth({...currentCost, recorder_conflict:{}}, healthyAudit), "Needs attention");
assert.equal(healthPanel.costHealth({...currentCost, enabled:false}, healthyAudit), "Not configured");
assert.match(healthPanel.recoveryActivity({recovery_activity:[{hour:1794420000, outcome:"recovered", attempts:2, last_error:"<test>"}]}), /Recovered/);
assert.match(healthPanel.recoveryActivity({recovery_activity:[{hour:1794420000, outcome:"recovered", attempts:2, last_error:"<test>"}]}), /&lt;test&gt;/);

const energy = "palpulse:powerpal_d8a5d6d91964_energy";
const cost = "palpulse:powerpal_d8a5d6d91964_cost";
const state = {
  release_watch:{installed:"1.0.2b18",channel:"stable",status:"up_to_date",available:null},
  meters: [{
    entry_id: "meter-one",
    title: "Test Powerpal",
    meter: "d8a5d6d91964",
    energy: { status: "Active", last_completed_utc_hour: 1794420000 },
    cost: { status: "Active", last_costed_hour: 1794420000 },
    pricing: { pricing_mode: "custom_time_of_use" },
    settings_revision: "version-one",
    tariff_versions: [{ effective_from: "2026-09-15" }],
    settings: { pricing_mode: "custom_time_of_use", peak_cents_per_kwh: 35, offpeak_cents_per_kwh: 20, daily_supply_cents: 118, daily_free_cap_kwh: 15, free_excess_cents_per_kwh: 25 },
    migration: { stage: "completed" },
    cost_migration: { stage: "completed" },
    statistics: { energy, cost },
    recent: {
      [energy]: [{ start: 1794412800, change: 0.8, sum: 100 }],
      [cost]: [{ start: 1794412800, change: 0.18, sum: 5 }],
    },
  }],
};

const panel = new Panel();
panel._data = state;
panel._meter = "meter-one";
const fakeHass = {
  states: {},
  services: { backup: { create_automatic: {} } },
  async callService(domain, service, data) {
    effects.service.push({ domain, service, data });
  },
  async callWS(message) {
    effects.webSocket.push(message);
    if (message.type === "palpulse/update_preferences") {
      state.release_watch={...state.release_watch,channel:message.channel||state.release_watch.channel,status:"available",available:{version:"1.0.2b19",prerelease:true}};
      return state.release_watch;
    }
    if (message.type === "palpulse/signal_sample") return {status:"ok",rssi:-75};
    if (message.type === "palpulse/download_diagnostics") {
      return {filename:"palpulse-diagnostics-test.zip",base64:"UEs="};
    }
    if (message.type === "palpulse/panel_info") {
      return state;
    }
    if (message.type === "palpulse/link_verified_cost") {
      return { linked: true, message: "PalPulse cost statistic linked" };
    }
    if (message.type === "palpulse/save_settings") {
      return { saved: true, message: "Settings saved", settings_revision: "version-two" };
    }
    if (message.type === "palpulse/missing_cost_preview") {
      return { status: "ready", digest: "d".repeat(64),
               missing_hours: 3, missing_charges: 1.42,
               preserved_existing_hours: 14, reason: "Verified" };
    }
    if (message.type === "palpulse/missing_cost_apply") {
      return { applied: true, missing_hours: 3,
               message: "Verified missing costs restored" };
    }
    if (message.type === "palpulse/day_cost_preview") {
      return { ok: true, plan: {
        digest: "f".repeat(64), repair_safe: true, day_hours: 24,
        original_daily_cost: null, recalculated_daily_cost: 4.55,
        hourly_preview: [
          {start:1794196800, kwh:1.2, original_cost:null,
           recalculated_cost:.24}
        ],
      }};
    }
    if (message.type === "palpulse/day_cost_apply") {
      return { started:true, message:"Protected daily repricing started" };
    }
    if (message.type === "palpulse/cost_reconcile_preview") {
      return { ok: true, plan: {
        digest: "c".repeat(64), verified_hours: 4, retained_hours: 0,
        baseline_verified: true, repair_safe: true, cost_counter_conflicts: [],
        blocking_conflicts: [], end_utc: 1794489600,
        missing_energy_hours: 0, last_sum: 12.34,
        free_uncertain_dates: [], issues: [],
        day_totals: [{ day: "2026-11-09", recorded: 2.65,
                       recomputed: 10.34, verified_hours: 24,
                       retained_hours: 0, missing_hours: 0,
                       recorded_complete: true }],
      }};
    }
    if (message.type === "palpulse/cost_repair_assess") {
      return {
        status: "material_change", can_replan: true,
        digest: "e".repeat(64), affected_count: 1,
        missing_energy_hours: 0, blocked_conflicts: 0,
        reason: "One previously recorded meter hour changed",
        changed_hours: [{
          start: 1794304800, local_hour: "11 Nov 2026, 09:00 AM",
          old_charge: 0.15, revised_charge: 0.19,
          reason: "Powerpal history was recovered",
        }],
      };
    }
    if (message.type === "palpulse/cost_repair_fix_energy") {
      return { started: true, message: "Verified energy rebase started" };
    }
    if (message.type === "palpulse/cost_reconcile_resume") {
      return { started: true, message: "Previous verified repair resumed" };
    }
    if (message.type === "palpulse/cost_reconcile_apply") {
      return { applied: true, changed_hours: 4,
               message: "Cost rows verified and checkpoint updated." };
    }
    if (message.type === "palpulse/replay_checkpoint") {
      return { accepted: true, message: "Replay request received" };
    }
    throw Error("Unexpected websocket command");
  },
};

function action(fields) {
  return {
    dataset: fields,
    hasAttribute(name) {
      return Object.hasOwn(fields, name.substring("data-".length));
    },
    closest() { return this; },
  };
}

async function click(fields) {
  const listener = panel.shadowRoot.listeners.get("click");
  assert.equal(typeof listener, "function", "delegated click listener must exist");
  return listener({ target: action(fields) });
}

(async () => {
  panel.connectedCallback();
  // Assign after mounting so the initial lifecycle has no background refresh
  // racing the explicit button-path assertions.
  panel._hass = fakeHass;

  // Advanced is collapsed by default; only two nested destinations.
  assert.ok(!panel.shadowRoot.innerHTML.includes('data-tab="migration"'));
  assert.ok(!panel.shadowRoot.innerHTML.includes('data-tab="debug"'));
  assert.ok(panel.shadowRoot.innerHTML.includes('data-advanced aria-expanded="false"'));
  await click({advanced:""});
  assert.ok(panel.shadowRoot.innerHTML.includes('data-tab="migration"'));
  assert.ok(panel.shadowRoot.innerHTML.includes('data-tab="debug"'));
  const sections = [
    ["overview","Consumption"],["electricity","Electricity tariff settings"],
    ["history","Recorded hourly history"],["recovery","Recovery activity"],
    ["settings","Connections and dashboard"],["migration","Historical data sources"],
    ["debug","Measurement pipeline"],["backups","Home Assistant backup"],
  ];
  for (const [tab,heading] of sections) {
    await click({tab});
    assert.equal(panel._tab,tab);
    assert.ok(panel.shadowRoot.innerHTML.includes(heading),tab+" did not render");
  }
  await click({tab:"settings"});
  assert.match(panel.shadowRoot.innerHTML,/Software updates/);
  assert.match(panel.shadowRoot.innerHTML,/Stable \+ betas/);
  await click({updateChannel:"beta"});
  assert.equal(effects.webSocket.at(-1).channel,"beta");
  assert.match(panel.shadowRoot.innerHTML,/1\.0\.2b19/);
  await click({"update-check":""});
  assert.equal(effects.webSocket.at(-1).type,"palpulse/update_preferences");
  delete state.release_watch;
  await click({tab:"debug"});
  await click({debugSection:"connection"});
  assert.ok(panel.shadowRoot.innerHTML.includes("Connection history"));
  assert.ok(panel.shadowRoot.innerHTML.includes("Not reported"));
  await click({diagRange:"7d"});
  assert.equal(panel._diagRange,"7d");
  await click({debugSection:"recording"});
  assert.ok(panel.shadowRoot.innerHTML.includes("ESP32 checkpoint"));
  await click({debugSection:"transport"});
  assert.ok(panel.shadowRoot.innerHTML.includes('data-setting="history_ack_service"'));
  await click({debugSection:"energy"});
  assert.ok(panel.shadowRoot.innerHTML.includes("Historical replay diagnostics"));
  await click({debugSection:"tools"});
  assert.ok(panel.shadowRoot.innerHTML.includes("Historical cost reconciliation"));
  // Every original Debug entry point still resolves to all original evidence.
  const oldDebugTargets = [
    ["ble","connection",["Connection history","View ESP32 checkpoint and acknowledgement details"]],
    ["transport","recording",["Transport and acknowledgements",'data-setting="history_ack_service"','data-settings-save']],
    ["energy","recording",["Historical replay diagnostics","Hourly allocation integrity","ESP32 checkpoint"]],
    ["measurement","measurements",["All measurement evidence and replay details","Stored native minutes inspected"]],
    ["cost","recording",["Cost recording diagnostics"]],
    ["recovery","activity",["Automatic recovery activity","Cost recovery activity"]],
    ["tools","tools",["Historical gap recovery","Historical cost reconciliation","data-cost-preview"]],
  ];
  const beforeNavigation = effects.webSocket.length;
  for (const [target, expectedTab, evidence] of oldDebugTargets) {
    await click({tab:"debug",openSection:target});
    assert.equal(panel._diagTab,expectedTab, "legacy target "+target);
    for (const label of evidence) assert.ok(panel.shadowRoot.innerHTML.includes(label),target+" lost "+label);
    assert.ok(panel.shadowRoot.innerHTML.includes("Download diagnostics ZIP"),"export unavailable in "+target);
    assert.ok(panel.shadowRoot.innerHTML.includes("Download ZIP with device names"),"identified export unavailable in "+target);
  }
  assert.equal(effects.webSocket.length,beforeNavigation,"diagnostics navigation must not invoke writes");
  await click({tab:"debug",openSection:"ble"});
  await click({debugSection:"recording"});
  assert.ok(panel.shadowRoot.innerHTML.includes("ESP32 checkpoint"));
  // Live Signal Finder is opt-in, scoped to the selected meter and stops on navigation.
  state.meters[0].signal_finder_available=true;
  await click({tab:"debug",openSection:"ble"});
  assert.match(panel.shadowRoot.innerHTML,/Start Signal Finder/);
  await click({"signal-toggle":""});
  assert.match(panel.shadowRoot.innerHTML,/-75 dBm/);
  assert.equal(effects.webSocket.at(-1).type,"palpulse/signal_sample");
  assert.equal(effects.webSocket.at(-1).entry_id,"meter-one");
  await click({debugSection:"recording"});
  assert.equal(panel._signalSession,null);
  await click({tab:"debug",openSection:"ble"});
  await click({"signal-toggle":""});
  await click({"signal-toggle":""});
  assert.equal(panel._signalSession,null);
  delete state.meters[0].signal_finder_available;
  // Conditional energy repair action must remain present in the protected tools.
  state.meters[0].energy_gap_previews=[{gap_start:1794412800,missing_kwh:0.8}];
  await click({debugSection:"tools"});
  assert.ok(panel.shadowRoot.innerHTML.includes('data-repair-gap="1794412800"'));
  delete state.meters[0].energy_gap_previews;
  await click({advanced:""});
  assert.equal(panel._tab,"overview");
  assert.ok(!panel.shadowRoot.innerHTML.includes('data-tab="migration"'));
  await click({tab:"settings"});
  assert.ok(!panel.shadowRoot.innerHTML.includes('data-setting="legacy_energy_statistic_id"'));
  assert.ok(!panel.shadowRoot.innerHTML.includes('data-setting="history_ack_service"'));
  await click({tab:"history"});
  assert.ok(!panel.shadowRoot.innerHTML.includes("Historical replay diagnostics"));
  assert.ok(!panel.shadowRoot.innerHTML.includes("Self-heal missing electricity costs"));
  await click({tab:"migration"});
  assert.ok(panel.shadowRoot.innerHTML.includes('data-setting="legacy_energy_statistic_id"'));
  assert.ok(panel._advancedOpen);

  await click({tab:"overview"});
  assert.match(panel.shadowRoot.innerHTML,/Today&#39;s usage/);
  assert.match(panel.shadowRoot.innerHTML,/System health/);
  assert.match(panel.shadowRoot.innerHTML,/data-chart-range="30d"/);
  state.meters[0].overview={timezone:"Australia/Melbourne",today_energy:{value:11.25,recorded:15,expected:15,complete:true},today_cost:{value:2.15,recorded:15,expected:15,complete:true},month_energy:{value:245.6,recorded:300,expected:301,complete:false},month_cost:{value:42.3,recorded:300,expected:301,complete:false},cost_enabled:true,hourly:[{label:"09:00",energy:0.5,complete:true,free:true},{label:"10:00",energy:null,complete:false}],daily:[{label:"27 Dec",energy:12.3,complete:false}]};
  panel.render();
  assert.match(panel.shadowRoot.innerHTML,/11\.25 kWh/);
  assert.match(panel.shadowRoot.innerHTML,/245\.60 kWh/);
  assert.match(panel.shadowRoot.innerHTML,/300\/301 hours recorded/);
  Object.assign(state.meters[0].overview,{estimated_month_cost:365,forecast_days:25,forecast_suspect:true,comparison_suspect:true,energy_change:-2});
  panel.render();
  assert.match(panel.shadowRoot.innerHTML,/365\.00/);
  assert.match(panel.shadowRoot.innerHTML,/measurement uncertainty/);
  assert.doesNotMatch(panel.shadowRoot.innerHTML,/Projection withheld/);
  Object.assign(state.meters[0].overview,{forecast_basis:"month",forecast_partial:true,forecast_month_elapsed_days:30});
  panel.render();
  assert.match(panel.shadowRoot.innerHTML,/25\/30 completed month days/);
  Object.assign(state.meters[0].overview,{forecast_basis:"recent_30_days"});
  panel.render();
  assert.match(panel.shadowRoot.innerHTML,/recent-history estimate/);
  Object.assign(state.meters[0].overview,{estimated_month_cost:null,forecast_days_available:6,forecast_status:"insufficient_days"});
  panel.render();
  assert.match(panel.shadowRoot.innerHTML,/Need 7 complete cost days · 6 available/);
  assert.match(panel.shadowRoot.innerHTML,/Scheduled free window/);
  assert.match(panel.shadowRoot.innerHTML,/class="usage-bar missing-bar"/);
  await click({chartRange:"7d"});
  assert.match(panel.shadowRoot.innerHTML,/27 Dec/);
  assert.match(panel.shadowRoot.innerHTML,/class="usage-bar partial-bar"/);
  assert.equal(panel._chartRange,"7d");
  await click({chartRange:"30d"});
  assert.equal(panel._chartRange,"30d");
  await click({"mobile-menu":""});
  assert.equal(panel._mobileMenu,true);
  await click({tab:"history"});
  assert.equal(panel._mobileMenu,false);

  state.meters[0].energy.measurement_integrity={recent_count:1,active_count:0,last_checked:1794420000,incidents:[{kind:"low_pulse",start:1794412800,end:1794416400,status:"activity_returned",observed_minutes:60,zero_minutes:58,mean_watts:1.4}]};
  await click({tab:"recovery"});
  assert.match(panel.shadowRoot.innerHTML,/Possible pulse detection interruption/);
  assert.match(panel.shadowRoot.innerHTML,/historical loss unverified/);
  await click({tab:"history"});
  assert.match(panel.shadowRoot.innerHTML,/Suspect/);
  await click({tab:"debug",openSection:"measurement"});
  assert.match(panel.shadowRoot.innerHTML,/Stored native minutes inspected/);
  assert.match(panel.shadowRoot.innerHTML,/Incident details/);
  assert.match(panel.shadowRoot.innerHTML,/No retained incident capture/);
  await click({diagIncident:"low_pulse_1794412800"});
  assert.equal(panel._diagIncident,"low_pulse_1794412800");
  await click({debugSection:"activity"});
  await click({diagActivity:"measurements"});
  assert.match(panel.shadowRoot.innerHTML,/Suspected pulse interruption/);
  assert.equal(panel._diagActivity,"measurements");
  delete state.meters[0].energy.measurement_integrity;

  // ACK is automatically discovered and enabled without manual action setup.
  state.meters[0].energy.ack_enabled = true;
  state.meters[0].energy.ack_service = "esphome.powerpal_proxy_palpulse_ack_8fed36da";
  state.meters[0].energy.ack_resolution = "Automatically discovered";
  await click({ tab: "settings" });
  assert.ok(panel.shadowRoot.innerHTML.includes('data-setting="history_ack_disabled"'),
            "The user must have a simple opt-out checkbox");
  assert.ok(!panel.shadowRoot.innerHTML.includes("Automatically discovered"));
  await click({tab:"debug",openSection:"transport"});
  assert.ok(panel.shadowRoot.innerHTML.includes("Automatically discovered"));
  await click({tab:"settings"});
  panel.shadowRoot.fields = [{
    dataset: { setting: "history_ack_disabled" },
    type: "checkbox", checked: true,
  }];
  panel.shadowRoot.listeners.get("change")({ target: panel.shadowRoot.fields[0] });
  panel.shadowRoot.fields = [];
  await click({ "settings-save": "" });
  assert.ok(effects.webSocket.some(x => x.type === "palpulse/save_settings"
    && x.changes.history_ack_disabled === true),
    "ACK opt-out must be saved explicitly, never inferred from an empty manual action");
  panel.shadowRoot.fields = [];

  // Inline editing must submit to the guarded WebSocket endpoint,
  // rather than navigating away or silently altering source state.
  await click({ tab: "electricity" });
  assert.ok(panel.shadowRoot.innerHTML.includes('data-setting="free_excess_cents_per_kwh"'));
  panel.shadowRoot.fields = [{
    dataset: { setting: "free_excess_cents_per_kwh" },
    type: "number", value: "19.75",
  }];
  // The 60-second automatic refresh must not discard an unsaved tariff edit.
  const inputListener = panel.shadowRoot.listeners.get("input");
  assert.equal(typeof inputListener, "function");
  inputListener({ target: panel.shadowRoot.fields[0] });
  panel.shadowRoot.fields = [];
  await panel.refresh();
  assert.ok(panel.shadowRoot.innerHTML.includes('value="19.75"'),
            "automatic refresh discarded a draft electricity rate");
  await click({ "settings-save": "" });
  const save = effects.webSocket.filter(x => x.type === "palpulse/save_settings").at(-1);
  assert.equal(save.entry_id, "meter-one");
  assert.equal(save.expected_revision, "version-one");
  assert.equal(save.changes.free_excess_cents_per_kwh, "19.75");
  assert.ok(effects.navigate.length === 0, "saving must stay inside sidebar");
  panel.shadowRoot.fields = [];

  // Daily cost rebuilding is available directly from hourly history.
  await click({ tab: "history" });
  assert.ok(panel.shadowRoot.innerHTML.includes("Recalculate an entire billing day"));
  assert.ok(panel.shadowRoot.innerHTML.includes('id="day-cost-date"'));
  panel._dayCostDate = "2026-11-09";
  await click({ "day-cost-preview": "" });
  assert.ok(panel.shadowRoot.innerHTML.includes("Recalculated daily charge"));
  assert.ok(panel.shadowRoot.innerHTML.includes("Unverified"),
            "unknown original day cost must not be labelled zero");
  assert.ok(effects.webSocket.some(x => x.type === "palpulse/day_cost_preview"
    && x.day === "2026-11-09"));
  await click({ "day-cost-apply": "" });
  assert.ok(effects.webSocket.some(x => x.type === "palpulse/day_cost_apply"
    && x.digest === "f".repeat(64) && x.expected_revision === "version-one"
    && x.day === "2026-11-09" && x.confirm === true),
    "daily apply requires reviewed digest, current revision and approval");

  // Missing-cost repair must remain visible without opening legacy history.
  await click({ tab: "recovery" });
  assert.ok(panel.shadowRoot.innerHTML.includes("Self-heal missing electricity costs"));
  await click({ "missing-cost-preview": "" });
  assert.ok(panel.shadowRoot.innerHTML.includes("Provable missing cost hours"));
  await click({ "missing-cost-apply": "" });
  assert.ok(effects.webSocket.some(x => x.type === "palpulse/missing_cost_apply"
    && x.confirm === true && x.digest === "d".repeat(64)),
    "missing-cost apply must preserve reviewed digest and demand confirmation");

  // Historical reconciliation is explicitly previewed in the sidebar,
  // and Apply sends the precise verified digest with confirmation.
  await click({ tab: "debug", openSection: "tools" });
  await click({ "cost-full": "" });
  assert.equal(panel._costFrom, "2026-09-15", "full-contract button must choose oldest saved tariff");
  await click({ "cost-preview": "" });
  assert.ok(panel.shadowRoot.innerHTML.includes("recorded versus recomputed costs"));
  assert.ok(panel.shadowRoot.innerHTML.includes("2026-11-09"));
  assert.ok(panel.shadowRoot.innerHTML.includes("10.34"));
  await click({ "cost-apply": "" });
  const previewCall = effects.webSocket.find(x => x.type === "palpulse/cost_reconcile_preview");
  const applyCall = effects.webSocket.find(x => x.type === "palpulse/cost_reconcile_apply");
  assert.equal(previewCall.entry_id, "meter-one");
  assert.equal(applyCall.entry_id, "meter-one");
  assert.equal(applyCall.digest, "c".repeat(64));
  assert.equal(applyCall.expected_revision, "version-one");
  assert.equal(applyCall.confirm, true);
  assert.ok(effects.confirms.some(x => x.includes("Recorder-inclusive backup")));

  // A stored interrupted repair must provide a direct resume action, with
  // its original protected dates rather than a confusing date-range error.
  state.meters[0].cost_repair = {
    status: "writing", resume_required: true,
    start_date: "2026-11-05", end_date: "2026-11-10",
    rows_committed: 12, total_rows: 144,
  };
  await panel.refresh();
  assert.ok(panel.shadowRoot.innerHTML.includes("Continue previous repair"));
  await click({tab:"overview"});
  assert.ok(panel.shadowRoot.innerHTML.includes("Protected repair requires review"));
  await click({tab:"debug",openSection:"tools"});
  await click({ "cost-resume": "" });
  assert.ok(effects.webSocket.some(x => x.type === "palpulse/cost_reconcile_resume" && x.confirm === true));
  state.meters[0].cost_repair = {
    status: "failed", resume_required: true,
    start_date: "2026-11-10", end_date: "2026-11-13",
    rows_committed: 12, total_rows: 66, failed_stage: "verifying_recorder_batches",
    last_error: "ValueError: Live cost checkpoint and Recorder sum disagree",
  };
  await panel.refresh();
  assert.ok(panel.shadowRoot.innerHTML.includes("Cost repair stopped"));
  assert.ok(panel.shadowRoot.innerHTML.includes("12 / 66"));
  assert.ok(panel.shadowRoot.innerHTML.includes("Live cost checkpoint and Recorder sum disagree"));
  await click({ "cost-assess": "" });
  assert.ok(panel.shadowRoot.innerHTML.includes("Recovery assessment"));
  assert.ok(panel.shadowRoot.innerHTML.includes("11 Nov 2026"));
  assert.ok(panel.shadowRoot.innerHTML.includes("Back up, rebuild and continue safely"));
  await click({ "cost-fix-energy": "" });
  assert.ok(effects.webSocket.some(x =>
    x.type === "palpulse/cost_repair_fix_energy"
    && x.expected_digest === "e".repeat(64)
    && x.confirm === true
  ), "safe cost rebase must be separately confirmed against the reviewed energy digest");

  await click({ linkcost: "" });
  assert.ok(effects.webSocket.some(x => x.type === "palpulse/link_verified_cost" && x.confirm === true));
  await click({ refresh: "" });
  assert.ok(effects.webSocket.some(x => x.type === "palpulse/panel_info"));

  await click({ route: "/config/integrations/integration/palpulse" });
  assert.deepEqual(effects.navigate, ["/config/integrations/integration/palpulse"]);

  await click({ csv: "" });
  assert.deepEqual(effects.downloads, [
    { href: "blob:palpulse-test", name: "palpulse-hourly-audit.csv" },
  ]);
  assert.ok(effects.blobs[0].parts.join("").includes("0.8,0.18"));
  await click({tab:"recovery"});
  assert.match(panel.shadowRoot.innerHTML,/Download diagnostics ZIP/);
  await click({diagnostics:""});
  assert.deepEqual(effects.downloads.at(-1),{href:"blob:palpulse-test",name:"palpulse-diagnostics-test.zip"});
  assert.equal(effects.blobs.at(-1).options.type,"application/zip");
  assert.equal(effects.webSocket.at(-1).type,"palpulse/download_diagnostics");
  assert.equal(effects.webSocket.at(-1).include_device_mapping,false);
  await click({diagnostics:"identified"});
  assert.equal(effects.webSocket.at(-1).include_device_mapping,true);

  await click({ backup: "" });
  assert.equal(effects.service[0].domain, "backup");
  assert.equal(effects.service[0].service, "create_automatic");
  assert.ok(effects.alerts.some(x => x.includes("Check Backups")));

  await click({ replay: "" });
  const replay = effects.webSocket.find(x => x.type === "palpulse/replay_checkpoint");
  assert.equal(replay.entry_id, "meter-one");
  assert.equal(replay.confirm, true);
  assert.ok(effects.confirms.length >= 2, "backup and replay need confirmation");
  assert.ok(effects.alerts.some(x => x.includes("Replay request received")));

  // Unrelated clicks should not call any action.
  const before = effects.webSocket.length;
  await panel.shadowRoot.listeners.get("click")({
    target: { closest: () => null },
  });
  assert.equal(effects.webSocket.length, before);

  panel.disconnectedCallback();
  console.log("PalPulse sidebar button paths passed: tabs, settings save, refresh, links, CSV, backup and replay.");
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
