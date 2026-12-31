import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock
import test_importer
from custom_components.palpulse.signal_finder import parse_signal, request_sample, signal_action

MAC = "d8a5d6d91964"
ACK = "esphome.proxy_palpulse_ack_1a2b3c4d"

class SignalFinderTests(unittest.IsolatedAsyncioTestCase):
    def test_validation(self):
        data = {"meter":MAC,"request_id":"9","valid":"true","rssi":"-76"}
        self.assertEqual(parse_signal(data,MAC,9),{"status":"ok","rssi":-76})
        self.assertIsNone(parse_signal(data,MAC,10))
        self.assertIsNone(parse_signal({**data,"meter":"001122334455"},MAC,9))
        self.assertIsNone(parse_signal({**data,"rssi":127},MAC,9))
        self.assertEqual(parse_signal({**data,"valid":"false"},MAC,9)["rssi"],None)

    async def test_request_only_matching_service_and_fresh_result(self):
        handler = None
        unsubscribed = []
        def listen(kind, callback):
            nonlocal handler
            handler = callback
            return lambda: unsubscribed.append(True)
        async def call(domain, action, data, **kwargs):
            self.assertEqual((domain,action),("esphome","proxy_palpulse_signal_1a2b3c4d"))
            handler(SimpleNamespace(data={"meter":MAC,"request_id":data["request_id"],"valid":"true","rssi":-75}))
        hass=SimpleNamespace(data={},bus=SimpleNamespace(async_listen=listen),services=SimpleNamespace(has_service=lambda *_:True,async_call=AsyncMock(side_effect=call)))
        importer=SimpleNamespace(mac=MAC,health={"ack_service":ACK})
        result=await request_sample(hass,importer,"meter")
        self.assertEqual(result["rssi"],-75)
        self.assertEqual(unsubscribed,[True])
        self.assertEqual((await request_sample(hass,importer,"meter"))["status"],"busy")
        importer.health["ack_service"]="script.reset"
        self.assertIsNone(signal_action(hass,importer))
        self.assertEqual((await request_sample(hass,importer,"meter"))["status"],"unsupported")
        hass.services.async_call.assert_awaited_once()
