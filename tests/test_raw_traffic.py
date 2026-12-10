"""Raw diagnostics without a database, network, SMS, or real device."""
import ast
import asyncio
import importlib.util
import logging
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("raw_runtime", ROOT / "app/core/runtime_logs.py")
logs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(logs)


class CaptureTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.buffer = logs.RuntimeLogBuffer(max_records=3)
        self.buffer_patch = patch.object(logs, "runtime_log_buffer", self.buffer)
        self.mode_patch = patch.object(logs, "is_debug_mode", return_value=True)
        self.buffer_patch.start()
        self.mode_patch.start()
        self.addCleanup(self.buffer_patch.stop)
        self.addCleanup(self.mode_patch.stop)

    async def test_off_means_no_payload_is_retained(self):
        with patch.object(logs, "is_debug_mode", return_value=False):
            await logs.record_tracker_traffic("h02", "tcp", b"secret", ("127.0.0.1", 1))
        self.assertEqual((await self.buffer.snapshot())["records"], [])

    async def test_exact_binary_hex_and_safe_readable_text_reach_live_subscriber(self):
        queue = await self.buffer.subscribe()
        payload = b"*HQ,123,LINK#\x00\xff\n<script>"
        with patch.object(logging.Logger, "_log") as file_logger:
            await logs.record_tracker_traffic("h02", "tcp", payload, ("127.0.0.1", 3), "123")
        file_logger.assert_not_called()
        row = (await queue.get())["record"]
        self.assertEqual(bytes.fromhex(row["tracker_traffic"]["hex"]), payload)
        self.assertEqual(row["tracker_traffic"]["imei"], "123")
        self.assertIn("+00:00", row["timestamp"])
        self.assertNotIn("\n", row["tracker_traffic"]["text"])
        self.assertFalse(row["tracker_traffic"]["truncated"])
        await self.buffer.unsubscribe(queue)

    async def test_explicit_truncation_and_original_length(self):
        await logs.record_tracker_traffic("h02", "udp", b"x" * 5000, ("127.0.0.1", 1))
        row = (await self.buffer.snapshot())["records"][0]
        self.assertEqual(row["tracker_traffic"]["captured_bytes"], 4096)
        self.assertEqual(row["tracker_traffic"]["bytes"], 5000)
        self.assertTrue(row["tracker_traffic"]["truncated"])
        self.assertIn("truncated", row["message"])

    async def test_memory_is_bounded_and_known_id_is_not_invented(self):
        for i in range(8):
            await logs.record_tracker_traffic("h02", "tcp", str(i).encode(), ("127.0.0.1", 1))
        rows = (await self.buffer.snapshot())["records"]
        self.assertEqual(len(rows), 3)
        self.assertEqual([r["id"] for r in rows], [6, 7, 8])
        self.assertIsNone(rows[0]["tracker_traffic"]["imei"])
        self.assertIn("unidentified", rows[0]["message"])

    async def test_capture_failure_does_not_raise_into_ingestion(self):
        with patch.object(self.buffer, "append", AsyncMock(side_effect=RuntimeError("offline"))):
            await logs.record_tracker_traffic("h02", "tcp", b"abc", ("127.0.0.1", 1))

    def gateway_classes(self, decoder):
        tree = ast.parse((ROOT / "app/core/gateway.py").read_text())
        classes = [n for n in tree.body if isinstance(n, ast.ClassDef)
                   and n.name in ["TCPDeviceHandler", "UDPProtocol"]]
        module = ast.Module(body=[ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0), *classes], type_ignores=[])
        ns = {"asyncio": asyncio, "logger": Mock(),
              "ProtocolRegistry": SimpleNamespace(get_decoder=lambda _: decoder),
              "connection_manager": Mock(), "NormalizedPosition": type("Position", (), {}),
              "record_tracker_traffic": logs.record_tracker_traffic}
        exec(compile(ast.fix_missing_locations(module), "gateway.py", "exec"), ns)
        return ns

    async def test_tcp_fragment_and_heartbeat_are_captured_before_decoding(self):
        decoder = SimpleNamespace(decode=AsyncMock(side_effect=[(None, 0), (None, 12)]))
        ns = self.gateway_classes(decoder)
        reader = SimpleNamespace(read=AsyncMock(side_effect=[b"*HQ,", b"123,LINK#", b""]))
        writer = Mock()
        writer.get_extra_info.return_value = ("127.0.0.1", 7)
        writer.wait_closed = AsyncMock()
        callback = AsyncMock()
        await ns["TCPDeviceHandler"](reader, writer, "h02", callback).handle()
        rows = (await self.buffer.snapshot())["records"]
        self.assertEqual([bytes.fromhex(r["tracker_traffic"]["hex"]) for r in rows], [b"*HQ,", b"123,LINK#"])
        callback.assert_not_called()
        self.assertEqual(decoder.decode.await_args_list[1].args[0], b"*HQ,123,LINK#")

    async def test_tcp_decoder_exception_still_leaves_received_bytes(self):
        ns = self.gateway_classes(SimpleNamespace(decode=AsyncMock(side_effect=ValueError("bad frame"))))
        reader = SimpleNamespace(read=AsyncMock(return_value=b"malformed"))
        writer = Mock()
        writer.get_extra_info.return_value = ("127.0.0.1", 7)
        writer.wait_closed = AsyncMock()
        await ns["TCPDeviceHandler"](reader, writer, "h02", AsyncMock()).handle()
        rows = (await self.buffer.snapshot())["records"]
        self.assertEqual(bytes.fromhex(rows[0]["tracker_traffic"]["hex"]), b"malformed")

    async def test_udp_is_captured_even_without_a_registered_decoder(self):
        ns = self.gateway_classes(None)
        await ns["UDPProtocol"]("unknown", AsyncMock())._process(b"\x00\xff", ("127.0.0.1", 9))
        row = (await self.buffer.snapshot())["records"][0]
        self.assertEqual(row["tracker_traffic"]["transport"], "udp")
        self.assertEqual(bytes.fromhex(row["tracker_traffic"]["hex"]), b"\x00\xff")


if __name__ == "__main__":
    unittest.main()
