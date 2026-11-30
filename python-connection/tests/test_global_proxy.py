import asyncio
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import global_proxy
import native_proxy
import profiles
from resident import Resident
from test_connection import config


class SettingsFixture:
    fields = native_proxy.MacSettings.fields
    desired = native_proxy.MacSettings.desired

    def __init__(self):
        self.value = {"HTTPEnable": 0, "HTTPPort": 1234}
        self.before = self.value.copy()

    def target(self):
        return "test"

    def read_or_change(self, target, expected=None, replacement=None, inspect=False):
        if expected is None:
            return self.value.copy()
        if expected != self.value:
            return False
        self.value = replacement.copy()
        return True


class LeaseTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.adapter = SettingsFixture()
        self.lease = global_proxy.Lease(Path(root.name), self.adapter)

    def test_normal_stop_and_startup_recovery(self):
        for _ in range(2):
            self.lease.acquire(27500)
            self.assertEqual(self.adapter.desired(27500), self.adapter.value)
            global_proxy.Lease(self.lease.path.parent, self.adapter).release()
            self.assertEqual(self.adapter.value, self.adapter.before)
            self.assertFalse(self.lease.path.exists())

    def test_external_http_update_preserved_while_https_restored(self):
        self.lease.acquire(27500)
        self.adapter.value.update(HTTPEnable=1, HTTPPort=8888, HTTPProxy="other")
        self.lease.release()
        self.assertEqual(self.adapter.value, {"HTTPEnable": 1, "HTTPPort": 8888, "HTTPProxy": "other"})

    def test_failed_write_and_restore_retry(self):
        self.lease.acquire(27500)
        with patch.object(self.adapter, "read_or_change", side_effect=native_proxy.ProxyError("denied")):
            with self.assertRaises(native_proxy.ProxyError):
                self.lease.release()
        self.assertTrue(self.lease.path.exists())
        self.lease.release()
        self.assertEqual(self.adapter.before,self.adapter.value)

    def test_settings_worker_restores_on_eof_and_broken_pipe(self):
        for broken in (False, True):
            with patch.object(native_proxy, "backend", return_value=self.adapter), patch.object(global_proxy.sys, "stdin") as pipe, patch("builtins.print") as report:
                if broken:
                    report.side_effect=BrokenPipeError
                    with self.assertRaises(BrokenPipeError): global_proxy.worker(self.lease.path.parent, 27800)
                else:
                    pipe.buffer.readline.return_value=b""
                    global_proxy.worker(self.lease.path.parent, 27800)
            self.assertEqual(self.adapter.before,self.adapter.value)
            self.assertFalse(self.lease.path.exists())


class CoexistenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_stop_global_during_two_real_passwordless_connections(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(profiles, "ROOT", Path(temp)):
            profiles.save("fixture", dict(config(), direct=["127.0.0.1"]), {"username": "u", "password":"p"})
            system = global_proxy.GlobalSession()
            cli = Resident()
            adapter = SettingsFixture()
            lease = global_proxy.Lease(profiles.ROOT, adapter)
            streams=[]
            async def echo(reader, writer):
                try:
                    while chunk:=await reader.read(64):
                        writer.write(chunk)
                        await writer.drain()
                finally:
                    writer.close()
            async def open_stream(resident):
                r,w=await asyncio.open_connection("127.0.0.1",resident.port)
                streams.append(w)
                w.write(f"CONNECT 127.0.0.1:{target} HTTP/1.1\r\n\r\n".encode())
                await w.drain()
                self.assertIn(b"200",await r.readuntil(b"\r\n\r\n"))
                return r,w
            server=await asyncio.start_server(echo,"127.0.0.1",0)
            target=server.sockets[0].getsockname()[1]
            try:
                await cli.start("fixture")
                await system.resident.start("fixture")
                lease.acquire(system.resident.port)
                self.assertNotEqual(cli.port,system.resident.port)
                r,w=await open_stream(cli)
                gr,gw=await open_stream(system.resident)
                for reader,writer in ((r,w),(gr,gw)):
                    writer.write(b"before")
                    self.assertEqual(await asyncio.wait_for(reader.readexactly(6),2), b"before")
                lease.release()
                await system.disable()
                self.assertEqual(await asyncio.wait_for(gr.read(),2),b"")
                w.write(b"after")
                self.assertEqual(await asyncio.wait_for(r.readexactly(5),2),b"after")
                self.assertEqual(adapter.value,adapter.before)
            finally:
                for w in streams:w.close()
                await cli.stop()
                await system.resident.stop()
                server.close()
                await server.wait_closed()
