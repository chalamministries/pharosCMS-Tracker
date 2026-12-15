"""Wire-format checks against the published H02 references, without live devices."""
import ast
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from test_h02_v8 import H02Decoder


class H02CommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_interval_dialects_match_reference_frames(self):
        expected = {
            's71': '*HQ,1234567890,S71,010203,22,30#\r\n',
            'd1': '*HQ,1234567890,D1,010203,30#\r\n',
            'xt': '*HQ,1234567890,XT,30#\r\n',
            'nxt': '*HQ,1234567890,NXT,30#\r\n',
        }
        with patch('protocols.h02.datetime') as clock:
            clock.now.return_value = datetime(2026, 12, 15, 1, 2, 3, tzinfo=timezone.utc)
            for dialect, packet in expected.items():
                with self.subTest(dialect=dialect):
                    fields = {'format': dialect, 'interval': 30, 'imei': '9999999999'}
                    preview = await H02Decoder().encode_command('set_interval', {
                        'imei': '1234567890', 'payload': json.dumps(fields),
                    })
                    dispatched = await H02Decoder().encode_command('set_interval', {
                        **fields, 'imei': '1234567890',
                    })
                    self.assertEqual(preview, packet.encode())
                    self.assertEqual(preview, dispatched)

    async def test_invalid_interval_never_silently_becomes_thirty_seconds(self):
        invalid = [
            {}, {'payload': 'set_interval 30'},
            {'format': 's20', 'interval': 30},
            {'format': 's71', 'interval': 4},
            {'format': 's71', 'interval': 3601},
            {'format': 'nxt', 'interval': 9},
            {'format': 'nxt', 'interval': 7201},
            {'format': 'd1', 'interval': True},
            {'format': 'd1', 'interval': 30.5},
            {'format': 'xt', 'interval': '30#\r\n*HQ,1234567890,CQ'},
        ]
        for fields in invalid:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                await H02Decoder().encode_command('set_interval', {'imei': '1234567890', **fields})

    async def test_documented_simple_commands(self):
        for command, code in [('request_position', 'CR'), ('get_info', 'INFO'), ('reboot', 'CQ')]:
            self.assertEqual(
                await H02Decoder().encode_command(command, {'imei': '1234567890'}),
                f'*HQ,1234567890,{code}#\r\n'.encode(),
            )
        for unverified in ('set_apn', 'arm', 'disarm', 'set_output'):
            with self.assertRaises(ValueError):
                await H02Decoder().encode_command(unverified, {'imei': '1234567890'})

    async def test_custom_command_is_one_ascii_body(self):
        for body in ('INFO#', '*HQ,1234567890,INFO#', 'INFO\r\nCQ', 'INFO\x7f', '信息'):
            with self.subTest(body=body), self.assertRaises(ValueError):
                await H02Decoder().encode_command('custom', {'imei': '1234567890', 'payload': body})
        self.assertEqual(
            await H02Decoder().encode_command('custom', {'imei': '1234567890', 'payload': 'XT,30'}),
            b'*HQ,1234567890,XT,30#\r\n',
        )

    def test_menu_requires_a_firmware_format(self):
        decoder = H02Decoder()
        info = decoder.get_command_info('set_interval')
        self.assertEqual(info['label'], 'Set reporting interval')
        fields = {f['key']: f for f in info['fields']}
        self.assertTrue(fields['format']['required'])
        self.assertEqual(fields['format']['default'], '')
        self.assertNotIn('set_output', decoder.get_available_commands())

    async def test_real_dispatch_callback_supplies_trusted_id_and_skips_invalid_queue_entries(self):
        # Execute the actual callback without importing the running server.
        source = Path(__file__).resolve().parents[1] / 'app/main.py'
        callback = next(n for n in ast.parse(source.read_text()).body
                        if isinstance(n, ast.AsyncFunctionDef) and n.name == 'command_callback')
        namespace = {
            'json': json, 'logger': logging.getLogger(__name__),
            'ProtocolRegistry': SimpleNamespace(get_decoder=lambda _: H02Decoder()),
        }
        commands = [
            SimpleNamespace(id=1, command_type='set_interval', payload='set_interval 30'),
            SimpleNamespace(id=2, command_type='set_interval', payload=json.dumps({
                'format': 'xt', 'interval': 60, 'imei': '9999999999',
            })),
        ]
        database = SimpleNamespace(
            get_device_by_imei=AsyncMock(return_value=SimpleNamespace(
                id=12, name='Test tracker', imei='1234567890', protocol='h02', is_active=True)),
            get_pending_commands=AsyncMock(return_value=commands),
            mark_command_sent=AsyncMock(),
        )
        namespace['get_db'] = lambda: database
        exec(compile(ast.Module(body=[callback], type_ignores=[]), str(source), 'exec'), namespace)
        writer = SimpleNamespace(write=Mock(), drain=AsyncMock())
        with self.assertLogs(__name__, level='WARNING') as logs:
            await namespace['command_callback']('1234567890', writer)
        self.assertEqual(len(logs.output), 1)
        self.assertIn('Invalid queued command 1', logs.output[0])
        writer.write.assert_called_once_with(b'*HQ,1234567890,XT,60#\r\n')
        database.mark_command_sent.assert_awaited_once_with(2)


if __name__ == '__main__':
    unittest.main()
