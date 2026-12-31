"""Global, read-only release notifications. Installation remains with HACS."""
from __future__ import annotations

import asyncio
from datetime import timedelta
import re
import time

from homeassistant.helpers.storage import Store

from .const import DOMAIN

KEY = f"{DOMAIN}_release_watch"
REPO = "https://github.com/iamhasantan/palpulse-homeassistant/releases"
API = "https://api.github.com/repos/iamhasantan/palpulse-homeassistant/releases?per_page=100"
NOTIFICATION = "palpulse_integration_update"
CHANNELS = ("off", "stable", "beta")
VERSION_RE = re.compile(r"v?(\d+)\.(\d+)\.(\d+)(?:(a|b|rc)(\d+))?\Z")


def version_key(tag):
    if not isinstance(tag, str) or len(tag) > 50:
        return None
    match = VERSION_RE.fullmatch(tag)
    if not match:
        return None
    major, minor, patch, phase, number = match.groups()
    return (int(major), int(minor), int(patch),
            {"a": 0, "b": 1, "rc": 2, None: 3}[phase], int(number or 0))


def newest_release(rows, installed, channel):
    """Compare versions, not publication dates. Never offer a downgrade."""
    current = version_key(installed)
    if channel not in ("stable", "beta") or current is None:
        return None
    candidates = []
    for row in rows:
        if not isinstance(row, dict) or row.get("draft") is not False:
            continue
        tag = row.get("tag_name")
        key = version_key(tag)
        if key is None or key <= current:
            continue
        prerelease = row.get("prerelease") is not False or key[3] < 3
        if channel == "stable" and prerelease:
            continue
        if key[3] == 0:  # alpha builds are not part of the beta channel
            continue
        candidates.append((key, {"version": tag, "prerelease": prerelease,
                                 "url": f"{REPO}/tag/{tag}"}))
    return max(candidates, key=lambda x: x[0])[1] if candidates else None


async def fetch_releases(hass):
    from homeassistant.helpers.aiohttp_client import async_get_clientsession
    session = async_get_clientsession(hass)
    async with asyncio.timeout(10):
        async with session.get(API, headers={"Accept": "application/vnd.github+json"},
                               allow_redirects=False) as response:
            response.raise_for_status()
            rows = await response.json()
    if not isinstance(rows, list):
        raise ValueError("Unexpected release response")
    return rows[:100]


class ReleaseWatch:
    def __init__(self, hass, installed):
        self.hass = hass
        self.installed = installed
        self.store = Store(hass, 1, KEY)
        self.channel = "stable"
        self.notified = None
        self.latest = None
        self.checked_at = None
        self.status = "waiting"
        self._last_attempt = None
        self._rows = None
        self._lock = asyncio.Lock()
        self._active = True
        self._unsub = None
        self._task = None

    async def load(self):
        data = await self.store.async_load() or {}
        if data.get("channel") in CHANNELS:
            self.channel = data["channel"]
        tag = data.get("notified")
        self.notified = tag if version_key(tag) is not None else None

    def snapshot(self):
        return {"installed": self.installed, "channel": self.channel,
                "available": self.latest, "checked_at": self.checked_at,
                "status": self.status}

    async def _save(self):
        await self.store.async_save({"channel": self.channel, "notified": self.notified})

    async def _dismiss(self):
        if self.notified is not None:
            await self.hass.services.async_call("persistent_notification", "dismiss",
                {"notification_id": NOTIFICATION}, blocking=True)
            self.notified = None
            await self._save()

    async def _evaluate(self):
        self.latest = newest_release(self._rows or [], self.installed, self.channel)
        self.status = "available" if self.latest else "up_to_date"
        if not self.latest:
            await self._dismiss()
        elif self.latest["version"] != self.notified and self._active:
            tag = self.latest["version"]
            kind = "prerelease" if self.latest["prerelease"] else "stable release"
            await self.hass.services.async_call("persistent_notification", "create", {
                "notification_id": NOTIFICATION,
                "title": "PalPulse update available",
                "message": f"Installed: {self.installed}. Available: {tag} ({kind}). "
                           f"[Release notes]({self.latest['url']}). "
                           "Install manually through HACS; no automatic installation."
            }, blocking=True)
            self.notified = tag
            await self._save()

    async def _check_locked(self):
        if not self._active:
            return
        if self.channel == "off":
            self.latest = None
            self.status = "off"
            await self._dismiss()
            return
        now = time.monotonic()
        if self._last_attempt is not None and now-self._last_attempt < 60:
            return
        self._last_attempt = now
        try:
            rows = await fetch_releases(self.hass)
            if not self._active:
                return
            self._rows = rows
            self.checked_at = int(time.time())
            await self._evaluate()
        except Exception:
            if self._active:
                self.status = "check_failed"

    async def check(self, _now=None):
        async with self._lock:
            await self._check_locked()
            return self.snapshot()

    async def set_channel(self, channel):
        if channel not in CHANNELS:
            raise ValueError("Unknown update channel")
        async with self._lock:
            if channel != self.channel:
                self.channel = channel
                await self._save()
                self.latest = None
                if channel == "off":
                    self.status = "off"
                    await self._dismiss()
                elif self._rows is not None:
                    await self._evaluate()
                else:
                    self.status = "waiting"
            await self._check_locked()
            return self.snapshot()

    def start(self):
        from homeassistant.helpers.event import async_track_time_interval
        self._unsub = async_track_time_interval(self.hass, self.check, timedelta(hours=6))
        self._task = self.hass.async_create_background_task(self.check(), "PalPulse release check")

    def stop(self):
        self._active = False
        if self._unsub:
            self._unsub()
        if self._task and not self._task.done():
            self._task.cancel()
