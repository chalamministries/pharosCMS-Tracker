"""
H02 Protocol Decoder
Supports H02 and compatible Chinese GPS tracker protocol.
Used by devices branded as H02, H08, H12, and many OEM clones.

Protocol reference:
  *HQ,<IMEI>,V1,<time>,<valid>,<lat>,<N/S>,<lon>,<E/W>,<speed>,<course>,<date>,<flags>,<io>,<volt>,<signal>#
  *HQ,<IMEI>,NBR,<time>,<mcc>,<mnc>,(<lac>,<cid>,<signal>,...),<volt>,<signal>,<date>#  (LBS/cell)
  *HQ,<IMEI>,HTBT,<volt>#   (heartbeat)
  *HQ,<IMEI>,LINK,<time>,<sat>,<rssi>,<bat%>,<steps>,<rolls>,<date>#  (link/status)
"""
import logging
import math
import re
import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple, Union

from models.schemas import NormalizedPosition
from . import BaseProtocolDecoder, ProtocolRegistry

logger = logging.getLogger(__name__)


def _parse_coord(value: str, hemi: str) -> Optional[float]:
    """
    Convert DDMM.MMMM / DDDMM.MMMM + hemisphere to decimal degrees.
    Returns None if the input is empty or unparseable.
    """
    value = value.strip()
    if not value:
        return None
    try:
        if not re.fullmatch(r'\d+\.\d+', value) or hemi.upper() not in ('N', 'S', 'E', 'W'):
            return None
        # V8 firmware can omit zero degree padding (e.g. 9.9068,W).
        deg, mins = divmod(float(value), 100)
        limit = 90 if hemi.upper() in ('N', 'S') else 180
        if mins >= 60 or deg + mins / 60 > limit:
            return None
        result = deg + mins / 60.0
        if hemi.upper() in ('S', 'W'):
            result = -result
        return result
    except (ValueError, IndexError):
        logger.warning(f"H02: Could not parse coordinate '{value}' '{hemi}'")
        return None


def _parse_time(time_str: str, date_str: str) -> Optional[datetime]:
    """Parse H02 time (HHMMSS) and date (DDMMYY) into a UTC datetime."""
    try:
        hh = int(time_str[0:2])
        mm = int(time_str[2:4])
        ss = int(time_str[4:6])
        dd = int(date_str[0:2])
        mo = int(date_str[2:4])
        yy = int(date_str[4:6])
        return datetime(2000 + yy, mo, dd, hh, mm, ss, tzinfo=timezone.utc)
    except (ValueError, IndexError):
        logger.warning(f"H02: Could not parse time '{time_str}' date '{date_str}'")
        return None


def _parse_flags(flags_hex: str) -> Dict[str, Any]:
    """
    Parse the H02 status/flags field (hex string).
    Bit 0 = ACC/ignition, bit 1 = charging, bit 2 = alarm, bit 3 = GPS signal OK.
    """
    sensors: Dict[str, Any] = {}
    try:
        flags = int(flags_hex, 16)
        sensors['ignition']      = bool(flags & 0x01)
        sensors['charging']      = bool(flags & 0x02)
        sensors['alarm_active']  = bool(flags & 0x04)
        sensors['gps_signal_ok'] = bool(flags & 0x08)
        sensors['flags_raw']     = flags_hex
    except (ValueError, TypeError):
        pass
    return sensors


@ProtocolRegistry.register("h02")
class H02Decoder(BaseProtocolDecoder):
    """
    H02 Protocol Decoder

    H02 is a widely-used ASCII protocol from Chinese GPS tracker manufacturers.
    Messages are framed as:  *HQ,<fields...>#

    Supported message types:
      V1   — standard GPS position report
      V4   — alternative position report (same layout as V1)
      V8   — SinoTrack position report with firmware-specific extension fields
      NBR  — cell-tower / LBS position (no GPS)
      HTBT — heartbeat / keepalive
      LINK — device status / link report
    """

    PORT = 5013
    PROTOCOL_TYPES = ['tcp']
    NATIVE_EVENTS = []

    # Regex to find a complete H02 message: *HQ,...#
    _MSG_RE = re.compile(r'\*HQ,([^#]+)#', re.ASCII)

    # ================================================================== #
    #  Command Registry                                                   #
    # ================================================================== #
    COMMAND_REGISTRY = {
        'request_position': {
            'label': 'Request location (CR firmware)',
            'description': 'Request a location using the CR command documented for HuaSunTeK-compatible H02 firmware.',
            'example': 'request_position',
            'requires_params': False,
            '_cmd': 'CR',
        },
        'get_info': {
            'label': 'Read device settings (INFO firmware)',
            'description': 'Query settings on H02 firmware supporting INFO. Does not change settings.',
            'example': 'get_info',
            'requires_params': False,
            '_cmd': 'INFO',
        },
        'set_interval': {
            'label': 'Set reporting interval',
            'description': 'Set the upload interval in seconds. Select the command format confirmed for your model/firmware; V1/V8 reports alone do not identify it.',
            'example': 'set_interval',
            'requires_params': True,
            'fields': [
                {'key': 'format', 'label': 'Firmware command format', 'type': 'select', 'required': True,
                 'default': '', 'options': [
                     {'value': '', 'label': 'Select the confirmed firmware format'},
                     {'value': 's71', 'label': 'H02 — S71'},
                     {'value': 'd1', 'label': 'Alternate H02 — D1'},
                     {'value': 'xt', 'label': 'HuaSunTeK H02 — moving interval (XT)'},
                     {'value': 'nxt', 'label': 'HuaSunTeK H02 — stopped interval (NXT)'},
                 ]},
                {'key': 'interval', 'label': 'Interval (seconds)', 'type': 'number',
                 'required': True, 'default': 30, 'min': 5, 'max': 7200, 'step': 1,
                 'help_text': '5–3600 seconds; stopped NXT interval: 10–7200 seconds. Sleeping trackers receive commands after reconnecting.'},
            ],
        },
        'reboot': {
            'label': 'Restart device (CQ firmware)',
            'description': 'Restart H02 firmware supporting CQ. Tracking pauses while the device reconnects.',
            'example': 'reboot',
            'requires_params': False,
            '_cmd': 'CQ',
        },
        'custom': {
            'description': 'Send an ASCII H02 command body for confirmed firmware, without *HQ, device ID, or # framing.',
            'example': 'INFO',
            'requires_params': True,
        },
    }

    # ================================================================== #
    #  Decode                                                             #
    # ================================================================== #

    async def decode(
        self,
        data: bytes,
        client_info: Dict[str, Any],
        known_imei: Optional[str] = None,
    ) -> Tuple[Union[NormalizedPosition, Dict[str, Any], None], int]:

        if not data:
            return None, 0

        try:
            text = data.decode('ascii', errors='ignore')
        except Exception:
            return None, len(data)

        match = self._MSG_RE.search(text)
        if not match:
            if len(data) > 2048:
                logger.warning("H02: Buffer overflow, resetting")
                return None, len(data)
            return None, 0

        consumed = match.end()
        payload  = match.group(1)
        parts    = payload.split(',')

        if len(parts) < 2:
            logger.warning(f"H02: Too few fields: {payload[:60]}")
            return None, consumed

        imei     = parts[0].strip()
        msg_type = parts[1].strip().upper()

        # ── Heartbeat ─────────────────────────────────────────────
        if msg_type == 'HTBT':
            sensors: Dict[str, Any] = {}
            if len(parts) > 2:
                try:
                    sensors['battery_voltage'] = float(parts[2])
                except ValueError:
                    pass
            response = f"*HQ,{imei},R12#\r\n".encode('ascii')
            return {'imei': imei, 'response': response, 'sensors': sensors}, consumed

        # ── Standard GPS position: V1 / V4 / V8 ───────────────────
        if msg_type in ('V1', 'V4', 'V8'):
            return self._parse_v1(parts, imei, consumed, msg_type)

        # ── Cell-tower (LBS) position: NBR ────────────────────────
        if msg_type == 'NBR':
            return self._parse_nbr(parts, imei, consumed)

        # ── Link / status report ───────────────────────────────────
        if msg_type == 'LINK':
            return self._parse_link(parts, imei, consumed)

        logger.debug(f"H02: Unhandled message type '{msg_type}' from {imei}")
        return None, consumed

    # ================================================================== #
    #  Message-type parsers                                               #
    # ================================================================== #

    def _parse_v1(
        self,
        parts: list,
        imei: str,
        consumed: int,
        msg_type: str = 'V1',
    ) -> Tuple[Optional[NormalizedPosition], int]:
        """
        V1 / V4 / V8 GPS position report. SinoTrack V1 uses a network
        tail (MCC, MNC, LAC, cell ID, battery %); V8 has a longer tail.
        Neither tail may be interpreted as the legacy optional sensors.

        Field layout (0-indexed after splitting on comma):
          0  IMEI
          1  V1
          2  HHMMSS        time
          3  A/V            GPS validity
          4  DDMM.MMMM     latitude
          5  N/S
          6  DDDMM.MMMM    longitude
          7  E/W
          8  speed (knots)
          9  course (degrees)
          10 DDMMYY         date
          11 flags (hex)
          12 IO status (hex, optional)
          13 battery voltage (optional)
          14 GSM signal (optional)
          15 altitude in metres (optional, some firmware variants)
        """
        if len(parts) < 11:
            logger.warning(f"H02 V1: Too few fields ({len(parts)}) for {imei}")
            return None, consumed

        time_str  = parts[2].strip()
        valid_chr = parts[3].strip().upper()
        lat_str   = parts[4].strip()
        lat_hemi  = parts[5].strip()
        lon_str   = parts[6].strip()
        lon_hemi  = parts[7].strip()
        date_str  = parts[10].strip()

        device_time = _parse_time(time_str, date_str)
        if device_time is None and msg_type == 'V8':
            return None, consumed
        device_time = device_time or datetime.now(timezone.utc)
        latitude    = _parse_coord(lat_str,  lat_hemi)
        longitude   = _parse_coord(lon_str,  lon_hemi)

        if latitude is None or longitude is None:
            logger.warning(f"H02 V1: Bad coordinates for {imei}")
            return None, consumed

        try:
            speed_kmh = float(parts[8]) * 1.852   # knots → km/h
        except (ValueError, IndexError):
            speed_kmh = 0.0

        try:
            course = float(parts[9])
        except (ValueError, IndexError):
            course = 0.0

        if msg_type == 'V8' and (not math.isfinite(speed_kmh) or speed_kmh < 0
                                or not math.isfinite(course) or not 0 <= course <= 360):
            return None, consumed

        sensors:  Dict[str, Any] = {}
        ignition: Optional[bool] = None
        sinotrack_v1 = (
            msg_type == 'V1' and len(parts) >= 16
            and re.fullmatch(r'\d{3}', parts[12].strip()) is not None
            and re.fullmatch(r'\d{1,3}', parts[13].strip()) is not None
            and all(re.fullmatch(r'\d{1,10}', value.strip()) is not None
                    and int(value) <= 4294967295 for value in parts[14:16])
        )
        sinotrack = msg_type == 'V8' or sinotrack_v1

        # Flags / status (field 11)
        if len(parts) > 11 and parts[11].strip():
            status = parts[11].strip()
            if sinotrack:
                sensors['flags_raw'] = status
                if re.fullmatch(r'[0-9A-Fa-f]{8}', status):
                    flags = int(status, 16)
                    # SinoTrack status: bit 10 is ignition (1=on), while
                    # alarm bits 0,1,2,18,19 are active-low. Bit 1 is SOS,
                    # not charging. No charging sensor is inferred here.
                    ignition = bool(flags & (1 << 10))
                    sensors['alarm_active'] = any(not flags & (1 << bit) for bit in (0,1,2,18,19))
            else:
                sensors = _parse_flags(status)
                ignition = sensors.pop('ignition', None)

        # IO status byte (field 12)
        if not sinotrack and len(parts) > 12 and parts[12].strip():
            try:
                sensors['io_status'] = int(parts[12].strip(), 16)
            except ValueError:
                pass

        # Battery voltage (field 13)
        if not sinotrack and len(parts) > 13 and parts[13].strip():
            try:
                sensors['battery_voltage'] = float(parts[13].strip())
            except ValueError:
                pass

        # GSM signal (field 14)
        if not sinotrack and len(parts) > 14 and parts[14].strip():
            try:
                sensors['gsm_signal'] = int(parts[14].strip())
            except ValueError:
                pass

        # Altitude in metres (field 15 — present in some firmware variants)
        altitude = 0.0
        if not sinotrack and len(parts) > 15 and parts[15].strip():
            try:
                altitude = float(parts[15].strip())
            except ValueError:
                pass

        satellites = None
        sensors['h02_message_type'] = msg_type
        sensors['h02_layout'] = ('sinotrack_v1' if sinotrack_v1 else
                                 'sinotrack_v8' if msg_type == 'V8' else 'legacy_h02')
        if sinotrack:
            # Preserve each variant's IO values; invalid readings stay absent.
            sensors.update({f'h02_io{i}': value.strip() for i, value in enumerate(parts[12:], 1)})
            def number(index, maximum):
                text = parts[index].strip() if len(parts) > index else ''
                if not re.fullmatch(r'\d{1,10}', text):
                    return None
                value = int(text)
                return value if value <= maximum else None
            for index, name, maximum in ((12,'mcc',999),(13,'mnc',999),
                                          (14,'lac',4294967295),(15,'cell_id',4294967295)):
                value = number(index, maximum)
                if value is not None:
                    sensors[name] = parts[index].strip() if name in ('mcc','mnc') else value
            if msg_type == 'V8':
                satellites = number(16, 255)
                signal = number(17, 31)
                voltage = number(18, 255)
                battery = number(19, 100)
                if signal is not None: sensors['gsm_signal'] = signal
                if voltage is not None: sensors['battery_voltage'] = voltage / 10.0
            else:
                # Only the confirmed five-IO V1 layout has battery at IO5.
                battery = number(16, 100) if len(parts) == 17 else None
            if battery is not None: sensors['battery_level'] = battery
            sensors['gps_signal_ok'] = valid_chr == 'A'

        valid = (valid_chr == 'A')
        if not valid:
            logger.debug(f"H02 V1: Invalid GPS fix (V) for {imei}, storing anyway")

        return NormalizedPosition(
            imei=imei,
            protocol="h02",
            device_time=device_time,
            server_time=datetime.now(timezone.utc),
            latitude=latitude,
            longitude=longitude,
            altitude=altitude,
            speed=speed_kmh,
            course=course,
            satellites=satellites,
            valid=valid,
            ignition=ignition,
            sensors=sensors,
            raw_data={'message_type': msg_type},
        ), consumed

    def _parse_nbr(
        self,
        parts: list,
        imei: str,
        consumed: int,
    ) -> Tuple[Optional[Dict[str, Any]], int]:
        """
        NBR — network-based (cell tower / LBS) location report.
        No GPS coordinates; stores cell info in sensors only.
        """
        sensors: Dict[str, Any] = {'message_type': 'NBR'}

        if len(parts) > 3:
            sensors['mcc'] = parts[3].strip()
        if len(parts) > 4:
            sensors['mnc'] = parts[4].strip()
        if len(parts) > 5:
            sensors['cell_info'] = ','.join(parts[5:]).strip().strip('()')

        logger.debug(f"H02 NBR: Cell location from {imei}")
        return {'imei': imei, 'sensors': sensors, 'raw_data': {'message_type': 'NBR'}}, consumed

    def _parse_link(
        self,
        parts: list,
        imei: str,
        consumed: int,
    ) -> Tuple[Optional[Dict[str, Any]], int]:
        """
        LINK — device status / link report.

        Layout:
          0  IMEI
          1  LINK
          2  HHMMSS
          3  satellites
          4  GSM signal
          5  battery %
          6  steps (pedometer, optional)
          7  rolls (optional)
          8  DDMMYY
        """
        sensors: Dict[str, Any] = {'message_type': 'LINK'}

        try:
            if len(parts) > 3:
                sensors['satellites']  = int(parts[3].strip())
            if len(parts) > 4:
                sensors['gsm_signal']  = int(parts[4].strip())
            if len(parts) > 5:
                sensors['battery_pct'] = int(parts[5].strip())
            if len(parts) > 6 and parts[6].strip():
                sensors['steps']       = int(parts[6].strip())
            if len(parts) > 7 and parts[7].strip():
                sensors['rolls']       = int(parts[7].strip())
        except (ValueError, IndexError):
            pass

        logger.debug(f"H02 LINK: Status from {imei}")
        return {'imei': imei, 'sensors': sensors, 'raw_data': {'message_type': 'LINK'}}, consumed

    # ================================================================== #
    #  Command encoding                                                   #
    # ================================================================== #

    async def encode_command(self, command_type: str, params: Dict[str, Any]) -> bytes:
        params = dict(params or {})
        imei = str(params.get('imei', '')).strip()
        if not re.fullmatch(r'[0-9]{1,20}', imei):
            raise ValueError('A numeric tracker ID is required')

        cmd_key = command_type.lower()
        if cmd_key == 'custom':
            raw = str(params.get('payload') or '').strip()
            if not raw:
                raise ValueError('Enter an H02 command body')
            return self._frame(imei, raw)

        # The form submits fields as JSON; queued commands already have a dict.
        payload = params.get('payload')
        if isinstance(payload, str) and payload.lstrip().startswith('{'):
            fields = json.loads(payload)
            if not isinstance(fields, dict):
                raise ValueError('Command fields must be an object')
            params.update(fields)

        if cmd_key == 'set_interval':
            command_format = params.get('format')
            if command_format not in ('s71', 'd1', 'xt', 'nxt'):
                raise ValueError('Select the command format confirmed for this firmware')
            value = params.get('interval')
            if isinstance(value, bool) or not re.fullmatch(r'[0-9]{1,5}', str(value)):
                raise ValueError('Interval must be a whole number of seconds')
            interval = int(value)
            minimum, maximum = (10, 7200) if command_format == 'nxt' else (5, 3600)
            if not minimum <= interval <= maximum:
                raise ValueError(f'Interval must be between {minimum} and {maximum} seconds')
            timestamp = datetime.now(timezone.utc).strftime('%H%M%S')
            if command_format == 's71':
                return self._frame(imei, f'S71,{timestamp},22,{interval}')
            if command_format == 'd1':
                return self._frame(imei, f'D1,{timestamp},{interval}')
            return self._frame(imei, f'{command_format.upper()},{interval}')

        info = self.COMMAND_REGISTRY.get(cmd_key, {})
        if info.get('_cmd'):
            return self._frame(imei, info['_cmd'])
        raise ValueError(f'No verified H02 preset for {command_type!r}; use a confirmed custom command')

    def _frame(self, imei: str, cmd: str) -> bytes:
        """Build a complete *HQ,<imei>,<cmd># message."""
        if not cmd.isascii() or any(ord(c) < 32 or ord(c) > 126 or c in '*#' for c in cmd):
            raise ValueError('Use one printable ASCII command body without packet framing')
        return f'*HQ,{imei},{cmd}#\r\n'.encode('ascii')

    # ================================================================== #
    #  Command metadata                                                   #
    # ================================================================== #

    def get_available_commands(self) -> List[str]:
        return list(self.COMMAND_REGISTRY.keys())

    def get_command_info(self, command_type: str) -> Dict[str, Any]:
        info = self.COMMAND_REGISTRY.get(command_type.lower(), {})
        return {
            'label':           info.get('label', command_type.replace('_', ' ').title()),
            'fields':          info.get('fields', []),
            'description':     info.get('description', 'Unknown command'),
            'example':         info.get('example', ''),
            'requires_params': info.get('requires_params', False),
        }
