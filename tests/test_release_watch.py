import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import test_importer
from custom_components.palpulse import release_watch as rw


def release(tag, pre=False, draft=False):
    return {"tag_name":tag,"prerelease":pre,"draft":draft}


class ReleaseWatchTests(unittest.IsolatedAsyncioTestCase):
    def test_selection(self):
        rows=[release("1.0.2b9",True),release("1.0.2b17",True),
              release("1.0.2b18",True),release("1.0.2"),release("1.0.3b1",True,True),
              release("1.0.3a1",True),release("invalid"),release("1.0.1")]
        self.assertEqual(rw.newest_release(rows,"1.0.2b16","stable")["version"],"1.0.2")
        self.assertEqual(rw.newest_release(rows,"1.0.1","beta")["version"],"1.0.2")
        self.assertIsNone(rw.newest_release(rows,"1.0.2","beta"))
        self.assertIsNone(rw.newest_release(rows,"1.0.2b16","off"))
        self.assertEqual(rw.newest_release(rows[:3],"1.0.2b9","beta")["version"],"1.0.2b18")
        self.assertIsNone(rw.newest_release(rows[:3],"1.0.2b9","stable"))

    async def test_channel_persistence_dedup_and_disable(self):
        hass=SimpleNamespace(services=SimpleNamespace(async_call=AsyncMock()))
        watch=rw.ReleaseWatch(hass,"1.0.2b17")
        watch.store=SimpleNamespace(async_load=AsyncMock(return_value={}),async_save=AsyncMock())
        await watch.load()
        with patch.object(rw,"fetch_releases",AsyncMock(return_value=[release("1.0.2b18",True)])) as fetch:
            self.assertEqual((await watch.check())["status"],"up_to_date")
            self.assertEqual((await watch.set_channel("beta"))["available"]["version"],"1.0.2b18")
            self.assertEqual((await watch.check())["available"]["version"],"1.0.2b18")
            fetch.assert_awaited_once()
            hass.services.async_call.assert_awaited_once()
            self.assertEqual(watch.notified,"1.0.2b18")
            await watch.set_channel("off")
            self.assertEqual(watch.status,"off")
            self.assertEqual(hass.services.async_call.await_args.args[:2],("persistent_notification","dismiss"))
            self.assertEqual(watch.store.async_save.await_args.args[0],{"channel":"off","notified":None})
            with self.assertRaises(ValueError):
                await watch.set_channel("invalid")

    async def test_failure_is_not_up_to_date(self):
        hass=SimpleNamespace(services=SimpleNamespace(async_call=AsyncMock()))
        watch=rw.ReleaseWatch(hass,"1.0.2b17")
        with patch.object(rw,"fetch_releases",AsyncMock(side_effect=TimeoutError)):
            self.assertEqual((await watch.check())["status"],"check_failed")
        hass.services.async_call.assert_not_awaited()
