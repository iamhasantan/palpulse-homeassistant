"""Guarded, journalled correction of PalPulse's own cumulative cost statistic.

A tariff edit NEVER changes Recorder. Admins must preview a bounded local-date
range, confirm its digest, and allow a verified Recorder-inclusive backup.
The writer is locked while comparing existing rows, importing corrected state
AND sum, and verifying each batch. A persisted plan makes crashes resumable.
"""
from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack, nullcontext
from datetime import datetime, timezone
import logging
import math
import time

from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics, statistics_during_period,
)
from homeassistant.helpers.recorder import get_instance
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .cost_reconcile_plan import billing_range, build_cost_plan, energy_fingerprint, HOUR
from .tariff_history import (
    CONF_TARIFF_VERSIONS, captured_tariff, validate_versions,
)
from .panel_settings import revision, pricing_revision
from .cost_reconcile_legacy_audit import audit_legacy_repair
from .cost_reconcile_drift import audit_changed_energy
import copy

_LOGGER = logging.getLogger(__name__)


def _queued_hours_covered(pending: list[dict], plan: dict) -> bool:
    """Only retire pending cost jobs that have independently proven charges."""
    indexed = {int(row["start"]): row for row in plan.get("rows", [])}
    return all(
        int(item["start"]) in indexed
        and indexed[int(item["start"])]["source"] in ("verified", "recorded_sum")
        for item in pending
    )


def _equal(a: float | None, b: float | None) -> bool:
    if a is None or b is None:
        return a is None and b is None
    try:
        return math.isclose(float(a), float(b), abs_tol=1e-5, rel_tol=0)
    except (TypeError, ValueError, OverflowError):
        return False


async def _read(hass, statistic_ids: tuple[str, str], start: int, end: int):
    def work():
        return statistics_during_period(
            hass,
            datetime.fromtimestamp(start, timezone.utc),
            datetime.fromtimestamp(end, timezone.utc),
            set(statistic_ids), "hour", {"energy": "kWh"},
            {"state", "sum", "change"},
        )
    # A Recorder read belongs on Recorder's own executor.
    return await get_instance(hass).async_add_executor_job(work)


async def preview_cost_reconciliation(
    hass, entry, start_day: str, end_day: str, *, end_utc=None,
) -> dict:
    """Read-only preview, independently recomputed when the user confirms."""
    from zoneinfo import ZoneInfo

    zone = hass.config.time_zone
    ZoneInfo(zone)
    start, end = billing_range(start_day, end_day, zone)
    # Current incomplete hour must NEVER be billed or tagged as a gap.
    end = min(end, int(time.time()) // HOUR * HOUR)
    if end_utc is not None:
        end = min(end, int(end_utc))
    if end <= start:
        raise ValueError("No completed hours in the selected date range")
    versions = entry.options.get(CONF_TARIFF_VERSIONS, [])
    ordered_versions = validate_versions(versions) if versions else []
    latest = ordered_versions[-1:]
    if ordered_versions and start_day < ordered_versions[0]["effective_from"]:
        raise ValueError(
            f"The selected period starts before the saved tariff contract "
            f"({ordered_versions[0]['effective_from']}). Select a date "
            "within a known contract term; older rates are not guessed"
        )
    if latest and latest[0]["options"] != captured_tariff(entry.options):
        raise ValueError(
            "Your current electricity rates differ from the newest dated "
            "tariff profile. Save the actual plan effective date and rates "
            "in the PalPulse Electricity tab before recalculating history"
        )
    meter = entry.data["meter_mac"]
    cost_id = f"{DOMAIN}:powerpal_{meter}_cost"
    energy_id = f"{DOMAIN}:powerpal_{meter}_energy"
    # Read two weeks before for the existing cumulative monetary anchor.
    # This works for the entire selected contract, not an arbitrary 14-day slice.
    rows = await _read(
        hass, (energy_id, cost_id), start - 14 * 86400, end,
    )
    energy = rows.get(energy_id, [])
    costs = rows.get(cost_id, [])
    result = build_cost_plan(
        energy, costs, versions, start, end, zone_name=zone,
    )
    result["start_date"] = start_day
    result["end_date"] = end_day
    return result


async def preview_single_day_recalculation(hass, entry, day: str) -> dict:
    """Read-only local-day verification and source-backed per-hour repricing."""
    from .day_cost import complete_day_plan
    start, end = billing_range(day, day, hass.config.time_zone)
    if end > (int(time.time()) // HOUR) * HOUR:
        raise ValueError("The selected local billing day is not complete")
    base = await preview_cost_reconciliation(hass, entry, day, day)
    cost_id = f"{DOMAIN}:powerpal_{entry.data['meter_mac']}_cost"
    snapshot = await _read(hass, (cost_id,), start - 2 * HOUR, end)
    return complete_day_plan(base, snapshot.get(cost_id, []), start, end)


async def _extend_plan_for_live_tail(
    hass, writer, manager, store, saved: dict,
    current_costs: dict[int, dict],
) -> None:
    """Shift newer live cumulative cost rows by the verified old correction.

    Never reprice an hour outside the original preview. The unchanged hourly
    differences are preserved, and newer statistics get their own verified
    Recorder-inclusive backup before their values are touched.
    """
    plan = saved["plan"]
    old_end = int(plan["rows"][-1]["start"])
    latest = writer._last_hour
    if latest is None or latest <= old_end:
        return
    last_original = next(
        (item for item in reversed(plan["rows"]) if item.get("old_sum") is not None),
        None,
    )
    if last_original is None:
        raise ValueError("Cannot extend correction without a trusted monetary anchor")
    if plan.get("day_recalculation") and int(last_original["start"]) != old_end:
        raise ValueError("The original day-ending cost checkpoint is missing")
    delta = float(plan["last_sum"]) - float(last_original["old_sum"])
    if not math.isfinite(delta):
        raise ValueError("Cannot carry forward a nonfinite historical cost change")
    later = [
        current_costs[t] for t in sorted(current_costs)
        if old_end < t <= latest
    ]
    if not later or int(later[-1]["start"]) != latest:
        raise ValueError(
            "Live cost checkpoint has no matching Recorder row. "
            "Resume paused without changing newer costs"
        )
    if not _equal(later[-1].get("sum"), writer._sum):
        raise ValueError(
            "Latest Recorder monetary sum differs from saved live cost checkpoint"
        )
    additions = []
    for row in later:
        try:
            old_sum = float(row["sum"])
            old_state = float(row["state"])
        except (ValueError, TypeError, OverflowError) as err:
            raise ValueError("Cannot shift an invalid live cost row") from err
        if not math.isfinite(old_sum) or not math.isfinite(old_state):
            raise ValueError("Cannot shift an invalid live cost row")
        additions.append({
            "start": int(row["start"]),
            "old_sum": old_sum, "old_state": old_state,
            "new_sum": round(old_sum + delta, 9),
            "new_state": round(old_state + delta, 9),
            "increment": None, "source": "carry_forward",
            "kwh": None, "date": None,
        })
    # Existing pre-repair backup predates these later live hours.
    backup_id = await manager._backup("before extending cost reconciliation")
    await manager._verify_prior_backup(backup_id)
    confirmed = await _read(
        hass, (writer.statistic_id,), old_end + HOUR, latest + HOUR,
    )
    actual = {
        int(row["start"]): row
        for row in confirmed.get(writer.statistic_id, [])
    }
    if any(
        not _equal(actual.get(item["start"], {}).get("sum"), item["old_sum"])
        or not _equal(actual.get(item["start"], {}).get("state"), item["old_state"])
        for item in additions
    ):
        raise ValueError(
            "Live cost rows changed while backing them up. "
            "The earlier repair journal was preserved"
        )
    plan["rows"].extend(additions)
    plan["last_sum"] = additions[-1]["new_sum"]
    plan["tail_carried_forward"] = True
    saved.setdefault("tail_backups", []).append(backup_id)
    await store.async_save(saved)
    current_costs.update(actual)


async def _rebase_changed_energy(
    hass, entry, saved: dict, store, importer, writer, manager,
    energy_rows: list[dict], cost_rows: dict[int, dict],
    *, expected_digest: str,
) -> tuple[dict, dict]:
    """Explicitly reprice the interrupted plan after its metering changed.

    No plan or source data is replaced without a NEW verified Recorder backup.
    Every current cost row must still match its immutable original value or
    one of the already-authorised old repair targets. An archival journal
    preserves the exact original digest and its verified pre-repair backup.
    """
    old_plan = saved["plan"]
    assessment = audit_changed_energy(
        saved, energy_rows, entry.options.get(CONF_TARIFF_VERSIONS, []),
        hass.config.time_zone,
    )
    if assessment.get("digest") != expected_digest:
        raise ValueError(
            "Energy changed since Fix was reviewed. Check changed hours again"
        )
    if not assessment.get("can_replan"):
        raise ValueError(
            assessment["reason"] + ". No cost changes were made"
        )
    new_plan = assessment["_plan"]
    originals = {
        int(row["start"]): row for row in old_plan["rows"]
    }
    desired = {
        int(row["start"]): row for row in new_plan["rows"]
    }
    if any(stamp not in desired for stamp in originals):
        raise ValueError(
            "The newer energy data removes a previously planned billing hour. "
            "Manual cost audit required; saved repair preserved"
        )
    # A row not in the old journal can only be added if Recorder has no
    # monetary value at that hour. Never seize an unrelated cost record.
    for stamp, row in desired.items():
        current = cost_rows.get(stamp)
        previous = originals.get(stamp)
        if previous is None:
            if current is not None or row.get("old_sum") is not None:
                raise ValueError(
                    f"Newly discovered UTC hour {stamp} has an existing cost "
                    "record without an original snapshot. Manual review needed"
                )
            continue
        if current is None:
            if previous.get("old_sum") is not None:
                raise ValueError(
                    f"Original cost record vanished at UTC {stamp}"
                )
            continue
        expected_sources = [
            (previous.get("old_sum"), previous.get("old_state")),
            (previous.get("new_sum"), previous.get("new_state")),
        ]
        other = saved.get("rebase_previous_targets", {}).get(str(stamp))
        if other:
            expected_sources.append((other.get("sum"), other.get("state")))
        if not any(
            _equal(current.get("sum"), total)
            and _equal(current.get("state"), state)
            for total, state in expected_sources
        ):
            raise ValueError(
                f"Cost at UTC {stamp} no longer matches the original or "
                "previously verified partial correction. Nothing was changed"
            )

    fresh_backup = await manager._backup(
        "before repricing an interrupted PalPulse cost correction"
    )
    await manager._verify_prior_backup(fresh_backup)
    latest = await _read(
        hass, (importer.statistic_id, writer.statistic_id),
        int(new_plan["start_utc"]) - HOUR,
        max(int(new_plan["end_utc"]),
            int(writer._last_hour + HOUR) if writer._last_hour is not None
            else int(new_plan["end_utc"])),
    )
    if energy_fingerprint(
        latest.get(importer.statistic_id, []),
        int(new_plan["start_utc"]), int(new_plan["end_utc"]),
    ) != expected_digest:
        raise ValueError(
            "Energy changed while the extra Recorder backup was being made. "
            "The old journal is untouched"
        )
    newest_cost = {
        int(row["start"]): row
        for row in latest.get(writer.statistic_id, [])
    }
    for stamp, old in originals.items():
        before, after = cost_rows.get(stamp), newest_cost.get(stamp)
        if before is None or after is None:
            if before is not None or after is not None:
                raise ValueError(
                    "Cost rows changed during the verified backup; "
                    "old journal retained"
                )
        elif not (
            _equal(before.get("sum"), after.get("sum"))
            and _equal(before.get("state"), after.get("state"))
        ):
            raise ValueError(
                "Cost rows changed while the verified backup ran; "
                "old journal retained"
            )

    # Archive first, so a later crash can recover the original journal,
    # original backup and every previously verified batch.
    archive_key = (
        f"{DOMAIN}_cost_reconcile_{importer.mac}_"
        f"before_rebase_{saved['digest'][:20]}"
    )
    await Store(hass, 1, archive_key).async_save(copy.deepcopy(saved))
    previous_targets = dict(saved.get("rebase_previous_targets", {}))
    previous_targets.update({
        str(stamp): {"sum": row["new_sum"], "state": row["new_state"]}
        for stamp, row in originals.items()
    })
    updated = {
        **saved,
        "status": "prepared",
        "digest": new_plan["digest"],
        "plan": new_plan,
        "rows_committed": 0,
        "backup_id": fresh_backup,
        "previous_repair_archive": archive_key,
        "previous_repair_digest": saved["digest"],
        "previous_repair_backup": saved["backup_id"],
        "rebased_from_partial": bool(saved.get("rows_committed", 0)),
        "rebase_previous_targets": previous_targets,
        "rebase_summary": {
            "changed_hours": assessment["affected_count"],
            "verified_backup": fresh_backup,
            "reason": "Source energy changed after the original preview",
        },
        "last_error": None,
        "failed_stage": None,
    }
    await store.async_save(updated)
    return updated, newest_cost


async def apply_cost_reconciliation(
    hass, entry, start_day: str, end_day: str, digest: str,
    *, progress=None, stage=None,
    allow_energy_rebase=False, expected_energy_digest=None,
    day_recalculation=False, automatic_native=False, automatic_end_utc=None,
) -> dict:
    """Backup -> journal -> compare -> commit -> verify, with crash resumption."""
    if not isinstance(digest, str) or len(digest) != 64:
        raise ValueError("Reconciliation preview digest is required")
    entry_id = entry.entry_id
    importer = hass.data.get(DOMAIN, {}).get(entry_id)
    writer = hass.data.get(f"{DOMAIN}_cost", {}).get(entry_id)
    manager = hass.data.get(f"{DOMAIN}_migration", {}).get(entry_id)
    cost_manager = hass.data.get(f"{DOMAIN}_cost_migration", {}).get(entry_id)
    if importer is None or writer is None or manager is None:
        raise ValueError("Energy, cost recorder or verified backup manager unavailable")
    if getattr(importer, "_native_repair", {}).get("status") in ("prepared", "writing", "verified"):
        raise ValueError("Finish protected native energy reconciliation first")
    if manager.busy or (cost_manager is not None and cost_manager.busy):
        raise ValueError("An existing historical migration is active")
    active = hass.data.setdefault(f"{DOMAIN}_cost_reconcile_active", {})
    if active.get(entry_id):
        raise ValueError("Another cost reconciliation is already running")
    active[entry_id] = True
    store = None
    saved = None
    repair_locks = AsyncExitStack()
    try:
        if automatic_native:
            await repair_locks.enter_async_context(importer._lock)
            await repair_locks.enter_async_context(writer._lock)
        store = Store(hass, 1, f"{DOMAIN}_cost_reconcile_{importer.mac}")
        saved = await store.async_load() or {}
        from . import unified_cost_recovery as unified
        if (await unified.active_recovery(hass, importer.mac)
                or unified.is_overlapping(await unified.originals(hass, importer.mac))):
            raise ValueError("Use Hourly history > Assess missing costs to recover both protected repairs")
        incomplete = saved.get("status") in ("prepared", "writing", "verified")
        automatic_native = bool(automatic_native)
        owned_native = automatic_native or bool(saved.get("automatic_native")) if incomplete else automatic_native
        if incomplete:
            day_recalculation = bool(saved.get("day_recalculation"))
            if day_recalculation and allow_energy_rebase:
                raise ValueError("Recalculate changed energy separately before resuming this day")
            if (
                saved.get("digest") != digest
                or saved.get("start_date") != start_day
                or saved.get("end_date") != end_day
            ):
                raise ValueError("An earlier repair is incomplete. Resume that same preview first")
            if stage is not None:
                stage("verifying_original_backup")
            await manager._verify_prior_backup(saved["backup_id"])
            if saved.get("pricing_revision") is not None:
                if saved["pricing_revision"] != pricing_revision(
                    entry.options, hass.config.time_zone,
                ):
                    raise ValueError("Historical tariff inputs changed during an interrupted repair. Review journal")
            elif saved.get("settings_revision") != revision(entry.options):
                raise ValueError("Older journal needs the private-beta protected revision recovery first")
            plan = saved["plan"]
            for backup_id in saved.get("tail_backups", []):
                await manager._verify_prior_backup(backup_id)
            if not plan.get("baseline_verified", True):
                raise ValueError("Saved cost correction has an unverified monetary baseline")
            # An EXPLICIT unsafe verdict is not a legacy format issue and
            # must never be overridden by reconstructing an incomplete
            # original snapshot. Only absence of the flag (0.3b1/0.3b2)
            # can be upgraded after a full independent audit.
            if plan.get("repair_safe") is False:
                breaks = plan.get("blocking_conflicts") or []
                first = breaks[0] if breaks else None
                detail = (
                    f" First unverified UTC hour {first['start']}: "
                    f"{first['reason']}" if first else ""
                )
                raise ValueError(
                    f"Saved repair explicitly flagged {len(breaks)} unsafe "
                    f"legacy cost-counter break(s).{detail} The {int(saved.get('rows_committed', 0))} "
                    "already-written hours and backup remain untouched"
                )
            legacy_needs_audit = "repair_safe" not in plan
        else:
            plan = (
                await preview_single_day_recalculation(hass, entry, start_day)
                if day_recalculation else
                await preview_cost_reconciliation(hass, entry, start_day, end_day, end_utc=automatic_end_utc)
                if automatic_native else await preview_cost_reconciliation(hass, entry, start_day, end_day)
            )
            if plan["digest"] != digest:
                raise ValueError("Recorder or tariff changed. Preview again before applying")
            if not plan.get("baseline_verified", True):
                raise ValueError(
                    "The earlier monetary baseline contains invalid Recorder rows. "
                    "Preview is read-only until those records are reviewed; "
                    "no historical cost rows were modified"
                )
            if not plan.get("repair_safe", False):
                raise ValueError(
                    f"{len(plan.get('blocking_conflicts', []))} historical cost "
                    "counter conflict(s) lack independently verified energy "
                    "and tariff evidence. Restore recoverable energy hours "
                    "first. Preview is read-only; Recorder is unchanged"
                )
            if not any(not _equal(row["old_sum"], row["new_sum"])
                       for row in plan["rows"]):
                return {
                    "applied": False, "message": "All verifiable costs already match.",
                    "changed_hours": 0,
                }
            # A reconciliation must reach the current cost checkpoint so the
            # live writer's durable cumulative baseline remains synchronized.
            if writer._last_hour is not None and (
                not plan["rows"] or (
                    writer._last_hour > plan["rows"][-1]["start"]
                    and not day_recalculation
                )
            ):
                raise ValueError("Cost checkpoint lies outside preview. Include the latest day")
            if writer._pending and not (day_recalculation or _queued_hours_covered(writer._pending, plan)):
                raise ValueError(
                    "Queued cost jobs include hours this preview cannot independently price. "
                    "Recover their missing energy or review the conflict before proceeding"
                )
            if day_recalculation and any(
                int(job["start"]) < plan["start_utc"] for job in writer._pending
            ):
                raise ValueError("Earlier queued cost jobs prevent safe day recalculation")
            # No Recorder mutation until backup has completed and been verified.
            backup_id = await manager._backup("before cost reconciliation")
            if day_recalculation or automatic_native:
                # Day mode changes *all* the day's original charges and
                # requires an explicitly confirmed, readable source backup.
                await manager._verify_prior_backup(backup_id)
            saved = {
                "status": "prepared", "digest": digest,
                "start_date": start_day, "end_date": end_day,
                "backup_id": backup_id, "plan": plan, "rows_committed": 0,
                "settings_revision": revision(entry.options),
                "pricing_revision": pricing_revision(
                    entry.options, hass.config.time_zone,
                ),
                "day_recalculation": bool(day_recalculation),
                "automatic_native": automatic_native,
            }
            await store.async_save(saved)

        async with (nullcontext() if automatic_native else importer._lock):
            async with (nullcontext() if automatic_native else writer._lock):
                if getattr(importer, "_native_repair", {}).get("status") in ("prepared", "writing", "verified"):
                    raise ValueError("Finish protected native energy reconciliation first")
                if manager.busy or (cost_manager and cost_manager.busy):
                    raise ValueError("A migration started during reconciliation")
                pending_to_check = writer._pending
                if incomplete and owned_native and plan.get("rows"):
                    # Later durable jobs remain queued until the frozen old tail
                    # is verified; they must not force a new historical backup.
                    pending_to_check = [j for j in writer._pending if int(j["start"]) <= int(plan["rows"][-1]["start"])]
                if pending_to_check and not (day_recalculation or _queued_hours_covered(pending_to_check, plan)):
                    raise ValueError("An unverified pending cost hour cannot be retired safely")
                if day_recalculation and any(
                    int(job["start"]) < plan["start_utc"] for job in writer._pending
                ):
                    raise ValueError(
                        "An earlier pending cost job appeared during the backup; "
                        "no historical costs were changed"
                    )
                if not incomplete:
                    # Detect a live measurement, plan edit or Recorder change
                    # while backup was running; do not write on stale evidence.
                    current = (
                        await preview_single_day_recalculation(hass, entry, start_day)
                        if day_recalculation else
                        await preview_cost_reconciliation(
                            hass, entry, start_day, end_day, end_utc=automatic_end_utc,
                        ) if automatic_native else await preview_cost_reconciliation(hass,entry,start_day,end_day)
                    )
                    if current["digest"] != digest:
                        raise ValueError("Recorder changed during backup. Preview again")
                else:
                    # Saved profile or session may have changed while interrupted.
                    # Require the still-selected contract to yield an identical
                    # preview when no rows have been committed yet.
                    if saved.get("rows_committed", 0) == 0 and not (owned_native and saved.get("status")=="writing"):
                        current = (
                        await preview_single_day_recalculation(hass, entry, start_day)
                        if day_recalculation else
                        await preview_cost_reconciliation(
                            hass, entry, start_day, end_day,
                        )
                    )
                        if owned_native and not day_recalculation:
                            current = await preview_cost_reconciliation(hass,entry,start_day,end_day,end_utc=plan["end_utc"])
                        if current["digest"] != digest:
                            raise ValueError("Tariff or Recorder changed. Review journal")
                cost_id = writer.statistic_id
                energy_id = importer.statistic_id
                if not plan["rows"]:
                    raise ValueError("No evidenced historical cost rows to reconcile")
                end_to_read = max(
                    int(plan["end_utc"]),
                    int(writer._last_hour + HOUR)
                    if writer._last_hour is not None else int(plan["end_utc"]),
                )
                rows_before = await _read(
                    hass, (energy_id, cost_id),
                    int(plan["start_utc"]) - HOUR, end_to_read,
                )
                live_digest = energy_fingerprint(
                    rows_before.get(energy_id, []),
                    int(plan["start_utc"]), int(plan["end_utc"]),
                )
                if live_digest != plan.get("energy_digest"):
                    # PRIVATE BETA AUTO-HEAL. Historical energy may have been
                    # safely imported after the saved plan was approved. Never
                    # assume that a changed Recorder fingerprint authorises
                    # a cost overwrite. Use the EXACT same independently
                    # priced audit, second verified backup, immutable
                    # original/target comparisons and archived-journal
                    # recovery required for the explicit Fix Energy action.
                    auto_reprice = (
                        incomplete and not day_recalculation
                        and not allow_energy_rebase
                        and entry.options.get("private_beta_auto_reprice", True) is True
                    )
                    if auto_reprice:
                        if stage is not None:
                            stage("auditing_changed_energy_for_safe_automatic_recovery")
                        report = audit_changed_energy(
                            saved, rows_before.get(energy_id, []),
                            entry.options.get(CONF_TARIFF_VERSIONS, []),
                            hass.config.time_zone,
                        )
                        if report.get("digest") != live_digest:
                            raise ValueError(
                                "Meter history changed during automatic assessment; "
                                "original cost journal retained"
                            )
                        if not report.get("can_replan"):
                            raise ValueError(
                                "Automatic cost recovery safely paused: "
                                + report["reason"]
                            )
                        expected_energy_digest = live_digest
                        if stage is not None:
                            stage("creating_verified_backup_for_safe_reprice")
                    elif not allow_energy_rebase:
                        raise ValueError(
                            "Meter energy changed since this cost plan was "
                            "prepared. Automatic recovery is disabled or this "
                            "journal requires manual review. Select Assess "
                            "changed energy to inspect the original hours"
                        )
                    if stage is not None:
                        stage("auditing_changed_energy_and_backup")
                    original_costs = {
                        int(row["start"]): row
                        for row in rows_before.get(cost_id, [])
                    }
                    saved, updated_costs = await _rebase_changed_energy(
                        hass, entry, saved, store, importer, writer, manager,
                        rows_before.get(energy_id, []), original_costs,
                        expected_digest=expected_energy_digest,
                    )
                    if auto_reprice:
                        saved["private_beta_automatic_reprice"] = {
                            "verified": True,
                            "affected_hours": int(
                                saved.get("rebase_summary", {}).get("changed_hours", 0)
                            ),
                            "source": "independently_priced_original_cost_snapshot",
                        }
                        await store.async_save(saved)
                    plan = saved["plan"]
                    digest = saved["digest"]
                    legacy_needs_audit = False
                    rows_before[cost_id] = list(updated_costs.values())
                elif allow_energy_rebase:
                    raise ValueError(
                        "Energy is unchanged since the saved repair. "
                        "Use Continue previous repair instead"
                    )
                if incomplete and legacy_needs_audit:
                    if stage is not None:
                        stage("auditing_saved_cost_plan")
                    # Older, partially committed journals predate the newer
                    # repair_safe field. Never treat absence as proof of
                    # danger or permission to bypass safety. Independently
                    # rebuild their ORIGINAL cost plan from the preserved
                    # pre-write rows, complete Recorder energy and dated
                    # tariff before writing any more monetary statistics.
                    saved["legacy_audit"] = audit_legacy_repair(
                        plan,
                        rows_before.get(energy_id, []),
                        entry.options.get(CONF_TARIFF_VERSIONS, []),
                        zone_name=hass.config.time_zone,
                    )
                    await store.async_save(saved)
                current_costs = {
                    int(row["start"]): row for row in rows_before.get(cost_id, [])
                }
                if stage is not None:
                    stage("protecting_new_live_costs")
                if day_recalculation:
                    if (writer._last_hour is None or
                            writer._last_hour < plan["end_utc"] - HOUR):
                        raise ValueError("Live monetary checkpoint predates this billing day")
                    anchor = current_costs.get(int(plan["start_utc"]) - HOUR)
                    if (anchor is None or
                            not _equal(anchor.get("sum"), plan["anchor_sum"]) or
                            not _equal(anchor.get("state"), plan["anchor_state"])):
                        raise ValueError("Immutable preceding cost anchor changed; no writes made")
                    final = current_costs.get(plan["end_utc"] - HOUR)
                    last_plan_row = next(
                        item for item in reversed(plan["rows"])
                        if int(item["start"]) == plan["end_utc"] - HOUR
                    )
                    old_final = bool(final) and (
                        _equal(final.get("sum"), plan["final_old_sum"]) and
                        _equal(final.get("state"), plan["final_old_state"])
                    )
                    new_final = bool(final) and (
                        _equal(final.get("sum"), last_plan_row["new_sum"]) and
                        _equal(final.get("state"), last_plan_row["new_state"])
                    )
                    if not (old_final or new_final):
                        raise ValueError("Day-ending cost row changed outside protected journal")
                # Validate existing plan rows before an optional extra backup.
                # Entire planned row set is checked before the first write.
                for item in plan["rows"]:
                    current_row = current_costs.get(int(item["start"]))
                    if current_row is None:
                        if item["old_sum"] is not None:
                            raise ValueError("Previously saved cost row vanished. No changes made")
                        continue
                    old_match = (
                        _equal(current_row.get("sum"), item["old_sum"])
                        and _equal(current_row.get("state"), item["old_state"])
                    )
                    new_match = (
                        _equal(current_row.get("sum"), item["new_sum"])
                        and _equal(current_row.get("state"), item["new_state"])
                    )
                    previous = saved.get("rebase_previous_targets", {}).get(
                        str(item["start"]),
                    )
                    previous_match = bool(previous) and (
                        _equal(current_row.get("sum"), previous.get("sum"))
                        and _equal(current_row.get("state"), previous.get("state"))
                    )
                    if not (old_match or new_match or previous_match):
                        raise ValueError(
                            "Unexpected Recorder cost change at UTC "
                            f"{item['start']}. Refusing an overwrite"
                        )

                await _extend_plan_for_live_tail(
                    hass, writer, manager, store, saved, current_costs,
                )
                max_written = int(plan["rows"][-1]["start"])
                metadata = {
                    "statistic_id": cost_id, "source": DOMAIN,
                    "name": "PalPulse electricity cost",
                    "unit_of_measurement": None, "unit_class": None,
                    "mean_type": StatisticMeanType.NONE, "has_sum": True,
                }
                if stage is not None:
                    stage("verifying_recorder_batches")
                saved["status"] = "writing"
                await store.async_save(saved)
                if progress is not None:
                    progress(int(saved.get("rows_committed", 0)), len(plan["rows"]))
                changed = 0
                for offset in range(0, len(plan["rows"]), 12):
                    chunk = plan["rows"][offset:offset + 12]
                    pending = []
                    for item in chunk:
                        stamp = int(item["start"])
                        current_row = current_costs.get(stamp)
                        if current_row is None or not (
                            _equal(current_row.get("sum"), item["new_sum"])
                            and _equal(current_row.get("state"), item["new_state"])
                        ):
                            pending.append({
                                "start": datetime.fromtimestamp(stamp, timezone.utc),
                                "state": float(item["new_state"]),
                                "sum": float(item["new_sum"]),
                            })
                    if pending:
                        async_add_external_statistics(hass, metadata, pending)
                        await asyncio.wait_for(
                            get_instance(hass).async_block_till_done(),
                            timeout=180,
                        )
                        changed += len(pending)
                    # A queue barrier is not proof that the transaction is
                    # visible. Retry reads, never the upsert, while rows are
                    # still their saved original or previously approved values.
                    from .cost_recorder import LIVE_COST_VERIFY_DELAYS
                    for delay in LIVE_COST_VERIFY_DELAYS:
                        if delay:
                            await asyncio.sleep(delay)
                        checked = await _read(hass, (energy_id,cost_id),
                                             int(chunk[0]["start"]),int(chunk[-1]["start"])+HOUR)
                        seen = checked.get(cost_id, [])
                        by_hour = {int(row["start"]):row for row in seen}
                        if len(by_hour)!=len(seen):
                            raise ValueError("Duplicate Recorder cost rows during repair")
                        waiting = False
                        for item in chunk:
                            row = by_hour.get(int(item["start"]), {})
                            if _equal(row.get("sum"),item["new_sum"]) and _equal(row.get("state"),item["new_state"]):
                                continue
                            previous = saved.get("rebase_previous_targets",{}).get(str(item["start"]))
                            original = (_equal(row.get("sum"),item["old_sum"])
                                        and _equal(row.get("state"),item["old_state"]))
                            prior = bool(previous) and (_equal(row.get("sum"),previous.get("sum"))
                                                        and _equal(row.get("state"),previous.get("state")))
                            if not (original or prior):
                                raise ValueError("Unexpected Recorder cost during repair; journal retained")
                            waiting = True
                        if not waiting:
                            break
                    else:
                        raise ValueError("Recorder failed to confirm a cost repair batch after bounded read-back retries. Resume the persisted journal")
                    saved["rows_committed"] = offset + len(chunk)
                    await store.async_save(saved)
                    if progress is not None:
                        progress(saved["rows_committed"], len(plan["rows"]))

                if stage is not None:
                    stage("updating_live_cost_checkpoint")
                # Keep the live writer's durable checkpoint aligned with the
                # new cost statistic. A restart must not restore the old sum.
                writer._last_hour = max_written
                writer._sum = float(plan["last_sum"])
                if not plan.get("tail_carried_forward"):
                    if plan["last_supply_date"]:
                        writer._last_supply_date = plan["last_supply_date"]
                    writer._free_used = dict(plan["free_used"])
                    writer._free_uncertain_dates.update(plan["free_uncertain_dates"])
                # If later hours were preserved, retain the writer's live
                # daily supply/free-cap state rather than restoring stale
                # values from the original historical preview.
                # Every retired pending job now has a verified Recorder cost
                # row in the confirmed batch. Never discard a job whose
                # original hour was missing or could not be priced.
                if writer._pending:
                    writer._pending = [
                        job for job in writer._pending
                        if int(job["start"]) not in {
                            int(item["start"]) for item in plan["rows"]
                            if item["source"] in ("verified", "recorded_sum")
                        }
                    ]
                writer._unpriced_hours.difference_update(
                    int(item["start"]) for item in plan["rows"]
                    if item["source"] in ("verified", "recorded_sum")
                )
                writer._error = None
                await writer._store.async_save(writer._snapshot())
                saved["status"] = "complete"
                saved["rows_committed"] = len(plan["rows"])
                await store.async_save(saved)
                _LOGGER.warning(
                    "PalPulse reconciled %d cost rows for %s; backup %s",
                    changed, importer.mac, saved["backup_id"],
                )
                return {
                    "applied": True, "changed_hours": changed,
                    "net_cost_change": float(plan["last_sum"])-float(next((r["old_sum"] for r in reversed(plan["rows"]) if r.get("old_sum") is not None),plan["anchor_sum"])),
                    "backup_id": saved["backup_id"],
                    "message": (
                        "Cost rows verified and live checkpoint updated. "
                        "Review the Home Assistant Energy day totals; any "
                        "unverifiable hours remain explicitly flagged"
                    ),
                }
    except Exception:
        # If no writes have even been queued, an unchanged prepared journal
        # must not prevent a new preview after Recorder advanced during backup.
        # Once writing starts we always retain the journal for safe resumption.
        if (
            store is not None and isinstance(saved, dict)
            and saved.get("status") == "prepared"
            and not saved.get("rows_committed")
            and not saved.get("rebased_from_partial")
        ):
            saved["status"] = "aborted"
            try:
                await store.async_save(saved)
            except Exception:
                _LOGGER.exception("Unable to checkpoint aborted PalPulse cost repair")
        raise
    finally:
        await repair_locks.aclose()
        active.pop(entry_id, None)
