"""SinoTrack V1 battery and network tails must not become legacy sensors."""
import unittest
import json
from pathlib import Path

from test_h02_v8 import H02Decoder, NormalizedPosition, frame


class H02V1Tests(unittest.IsolatedAsyncioTestCase):
    async def test_documented_fixtures_match_decoder(self):
        fixtures = json.loads((Path(__file__).resolve().parents[1] / 'docs/sinotrack-fixtures.json').read_text())
        for fixture in fixtures['fixtures']:
            with self.subTest(name=fixture['name']):
                packet = fixture['packet'].encode('ascii')
                p, consumed = await H02Decoder().decode(packet, {})
                self.assertEqual(consumed, len(packet))
                self.assertIsInstance(p, NormalizedPosition)
                for key, expected in fixture['expected'].items():
                    if key == 'message_type':
                        actual = p.raw_data[key]
                    elif key == 'speed_kmh':
                        actual = p.speed
                    elif key in ('ignition', 'altitude', 'satellites'):
                        actual = getattr(p, key)
                    else:
                        actual = p.sensors.get(key)
                    self.assertEqual(actual, expected, key)

    async def decode(self, tail, kind='V1'):
        packet = frame(kind, tail)
        position, consumed = await H02Decoder().decode(packet, {'ip': '127.0.0.1'})
        self.assertEqual(consumed, len(packet))
        self.assertIsInstance(position, NormalizedPosition)
        return position

    async def test_five_io_v1_decodes_percentage_and_network(self):
        p = await self.decode(',310,00,13314,179813896,86')
        self.assertEqual(p.sensors['battery_level'], 86)
        self.assertEqual(p.sensors['h02_io5'], '86')
        self.assertEqual(p.sensors['mcc'], '310')
        self.assertEqual(p.sensors['mnc'], '00')
        self.assertEqual(p.sensors['lac'], 13314)
        self.assertEqual(p.sensors['cell_id'], 179813896)
        self.assertEqual(p.raw_data['message_type'], 'V1')
        self.assertEqual(p.sensors['h02_message_type'], 'V1')
        self.assertEqual(p.sensors['h02_layout'], 'sinotrack_v1')
        self.assertEqual(p.altitude, 0)
        self.assertFalse(p.ignition)
        self.assertFalse(p.sensors['alarm_active'])
        self.assertTrue(p.sensors['gps_signal_ok'])
        for key in ('battery_voltage', 'gsm_signal', 'io_status', 'charging'):
            self.assertNotIn(key, p.sensors)

    async def test_percentage_boundaries(self):
        for value in ('0', '100'):
            with self.subTest(value=value):
                p = await self.decode(',310,00,101,202,' + value)
                self.assertEqual(p.sensors['battery_level'], int(value))

    async def test_bad_battery_never_becomes_zero_or_voltage(self):
        for value in ('', '-1', '101', 'garbled', 'NaN', '86.5', '9' * 100):
            with self.subTest(value=value):
                p = await self.decode(',310,00,101,202,' + value)
                self.assertEqual(p.sensors['h02_io5'], value)
                self.assertNotIn('battery_level', p.sensors)
                self.assertNotIn('battery_voltage', p.sensors)

    async def test_missing_battery_preserves_network_without_inventing_sensors(self):
        p = await self.decode(',310,00,101,202')
        self.assertEqual(p.sensors['cell_id'], 202)
        self.assertNotIn('battery_level', p.sensors)
        self.assertNotIn('battery_voltage', p.sensors)

    async def test_unknown_longer_v1_tail_is_not_v8_or_five_io_battery(self):
        p = await self.decode(',310,00,101,202,11,17,40,97')
        self.assertNotIn('battery_level', p.sensors)
        self.assertNotIn('battery_voltage', p.sensors)
        self.assertIsNone(p.satellites)
        self.assertEqual(p.sensors['h02_io8'], '97')

    async def test_message_type_controls_tail_mapping(self):
        p = await self.decode(',310,00,101,202,11', kind='V8')
        self.assertEqual(p.sensors['h02_message_type'], 'V8')
        self.assertEqual(p.sensors['h02_layout'], 'sinotrack_v8')
        self.assertEqual(p.satellites, 11)
        self.assertNotIn('battery_level', p.sensors)
        p = await self.decode(',0A,3.7,22,15,86')
        self.assertEqual(p.sensors['battery_voltage'], 3.7)
        self.assertNotIn('battery_level', p.sensors)
        self.assertEqual(p.sensors['h02_layout'], 'legacy_h02')
        self.assertEqual(p.sensors['h02_message_type'], 'V1')


if __name__ == '__main__':
    unittest.main()
