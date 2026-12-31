"""Read-only, on-demand connected-peer RSSI; no Recorder or cursor writes."""
from __future__ import annotations

import asyncio
import secrets
import time
from homeassistant.core import callback
from .checkpoint import derive_replay_service
from .const import DOMAIN
from .history import normalize_mac

EVENT = "esphome.palpulse_signal"


def signal_action(hass, importer):
    replay = derive_replay_service(str(importer.health.get("ack_service") or ""))
    action = replay.replace("_palpulse_replay_", "_palpulse_signal_") if replay else None
    return action if action and hass.services.has_service(*action.split(".", 1)) else None


def parse_signal(data, meter, token):
    """Accept only the requested meter and nonce; invalid replies never mean 0 dBm."""
    try:
        if normalize_mac(str(data.get("meter", ""))) != normalize_mac(meter):
            return None
        if int(data["request_id"]) != token:
            return None
        if data.get("valid") in ("false", False):
            return {"status": "unavailable", "rssi": None}
        if data.get("valid") not in ("true", True):
            return None
        rssi = int(data["rssi"])
        if not -127 <= rssi <= 20:
            return None
        return {"status": "ok", "rssi": rssi}
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return None


async def request_sample(hass, importer, entry_id):
    """One in-flight request per meter, bounded to one request/sec across clients."""
    action = signal_action(hass, importer)
    if not action:
        return {"status": "unsupported", "rssi": None}
    busy = hass.data.setdefault(f"{DOMAIN}_signal_busy", set())
    last = hass.data.setdefault(f"{DOMAIN}_signal_last", {})
    now = time.monotonic()
    if entry_id in busy or now - last.get(entry_id, -100) < 0.9:
        return {"status": "busy", "rssi": None}
    busy.add(entry_id)
    last[entry_id] = now
    token = secrets.randbelow(2**31 - 1) + 1
    future = asyncio.get_running_loop().create_future()
    @callback
    def receive(event):
        sample = parse_signal(event.data, importer.mac, token)
        if sample is not None and not future.done():
            future.set_result({**sample, "at": time.time()})
    unsubscribe = None
    try:
        unsubscribe = hass.bus.async_listen(EVENT, receive)
        async with asyncio.timeout(1.8):
            await hass.services.async_call(*action.split(".", 1),
                                           {"request_id": token}, blocking=False)
            return await future
    except TimeoutError:
        return {"status": "timeout", "rssi": None}
    except Exception:
        return {"status": "unavailable", "rssi": None}
    finally:
        if unsubscribe:
            unsubscribe()
        if not future.done():
            future.cancel()
        busy.discard(entry_id)
