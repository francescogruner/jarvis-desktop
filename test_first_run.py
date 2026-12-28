"""Public first-run paths. No microphone, external API or desktop interaction."""
import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import aiohttp

import diagnostica
import jarvis


class FirstRun(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.socket = SimpleNamespace(closed=False, send_json=AsyncMock())
        self.session = jarvis.Session(self.socket)

    async def asyncTearDown(self):
        await self.session.stop()

    async def test_no_model_or_desktop_for_check(self):
        data = diagnostica._normalizza({"libera": 1 << 20, "ram": 2 << 20, "cpu": 22, "name": "excluded"})
        with patch.object(jarvis.Modello, "da_ambiente") as provider, \
             patch.object(self.session.agent, "start") as desktop, \
             patch.object(diagnostica, "raccogli", AsyncMock(return_value=data)) as read:
            await self.session.event({"k": "checkup", "lang": "en"})
            await self.session.event({"k": "checkup", "lang": "it"})
            await self.session.work
            read.assert_awaited_once()
            desktop.assert_not_called()
            provider.assert_not_called()
        payload = self.socket.send_json.await_args.args[0]
        self.assertEqual(payload["k"], "checkup")
        self.assertIn("Memory usage 50%", payload["msg"])
        self.assertNotIn("excluded", payload["msg"])
        self.assertFalse(self.session.configured)

    async def test_cannot_inject_setup_check_into_session(self):
        self.session.configured = True
        with patch.object(diagnostica, "raccogli", AsyncMock()) as read:
            await self.session.event({"k": "checkup", "lang": "en"})
            await asyncio.sleep(0)
            read.assert_not_awaited()

    async def test_check_alias_is_exact(self):
        self.session.configured = self.session.english = True
        with patch.object(diagnostica, "raccogli", AsyncMock(return_value=diagnostica._normalizza({}))) as read:
            await self.session.command("Run a system check.")
            await self.session.work
            read.assert_awaited_once()
            self.assertIn("Unavailable", self.socket.send_json.await_args.args[0]["msg"])
            with patch.object(self.session.agent, "start") as desktop:
                await self.session.command("Describe a system check")
                desktop.assert_called_once()
                read.assert_awaited_once()

    async def test_browser_must_authenticate_first(self):
        connected = asyncio.Event()
        url, runner, closed = await jarvis.serve(connected=connected)
        origin, token = url.split("/#")
        try:
            async with aiohttp.ClientSession() as client:
                async with client.ws_connect(origin+"/session", origin=origin) as ws:
                    await ws.send_json({"k": "checkup"})
                    self.assertNotEqual((await ws.receive()).type, aiohttp.WSMsgType.TEXT)
                    self.assertFalse(connected.is_set())
                async with client.ws_connect(origin+"/session", origin=origin) as ws:
                    await ws.send_str(token)
                    self.assertEqual((await ws.receive_json())["k"], "hello")
                    self.assertTrue(connected.is_set())
            await asyncio.wait_for(closed.wait(), 3)
        finally:
            await runner.cleanup()
