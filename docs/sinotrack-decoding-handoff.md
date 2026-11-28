# SinoTrack / H02 decoding handoff

Prepared 2026-11-28 for integration into another application's database pipeline.
Scope: the Routario decoder deployed from revision
`a07e553fee3803ab62cd82f9d763edbe018b0644`, plus the V1 battery correction
and automatic SinoTrack V1 motion display policy.
This describes the supported packet layouts, not every SinoTrack firmware.

## Transport, framing and indexing

Trackers send ASCII over TCP, not HTTP POST. An upstream relay may wrap these
packets in HTTP/JSON; unwrap the original ASCII before applying these rules.
Keep the original packet, tracker ID, receive time, message type and detected
layout with every database record. Preserve identifiers and network codes as
strings, including leading zeroes.

Recognized network-layout V1 packets now emit `sensors.h02_message_type="V1"`
and `sensors.h02_layout="sinotrack_v1"`; V8 emits `"V8"` and `"sinotrack_v8"`.
Persist these fields with telemetry. They allow downstream apps to select a
display policy without hard-coding device IDs. Legacy V1/V4 do not receive a
SinoTrack layout marker merely because the message type starts with V; they emit
`h02_layout="legacy_h02"` instead. Every decoded location packet updates both
metadata fields, preventing cached V1 classification after a layout switch.

A frame starts `*HQ,` and ends `#`. TCP reads can contain partial frames or
several frames: buffer until `#`, consume one complete frame, then continue.
The current decoder accepts its configured two-letter manufacturer pattern;
do not assume a TCP read is exactly one packet. Unknown messages should be
retained for diagnostics rather than guessed into a known layout.

**All indexes below are zero-based AFTER removing `*HQ,` and the final `#`.**
Split the remaining text on commas, preserving empty fields. Thus `p[0]` is
the tracker ID; the manufacturer's prefix is not an array element. The status
word at `p[11]` is field 13 when counting the original packet from `HQ` as 1.

## Common location fields

| Payload index | Field | Interpretation |
|---|---|---|
| 0 | Device ID | String; may be a 10-digit serial rather than a 15-digit IMEI |
| 1 | Message type | Current location dispatcher accepts V1, V4 and V8 |
| 2 | Time | UTC `HHMMSS` |
| 3 | GPS validity | `A` valid, `V` invalid; retain separately from movement |
| 4, 5 | Latitude, hemisphere | Degrees/minutes and N/S |
| 6, 7 | Longitude, hemisphere | Degrees/minutes and E/W |
| 8 | Speed | Knots; multiply by 1.852 for km/h |
| 9 | Course | Degrees clockwise from north |
| 10 | Date | `DDMMYY`; current implementation uses year `2000 + YY` |
| 11 | Status | Eight hexadecimal characters representing a 32-bit word |

Coordinates are degrees plus minutes / 60, not decimal degrees directly.
For example, `3800.0000,N` becomes +38 degrees and `00900.0000,W` becomes
-9 degrees. Longitude may omit degree padding: `9.9068,W` means
`-(9.9068 / 60)` degrees. Minutes must be below 60; latitude/longitude must
stay within 90/180 degrees, with valid hemisphere characters.

The current V8 path rejects invalid dates/times, nonfinite/negative speed,
and course outside 0–360. The shared schema turns speeds above 300 km/h into
null. A legacy V1/V4 fallback substitutes receive-time UTC when device time
cannot be parsed; distinguish such a fallback from an authentic device time
in the other application. Do not silently trust malformed timestamps.

## SinoTrack V1: five-IO battery layout

| Payload index | Raw sensor | Meaning | Normalized value |
|---|---|---|---|
| 12 | h02_io1 | MCC | mcc, string |
| 13 | h02_io2 | MNC | mnc, string |
| 14 | h02_io3 | Location area code | lac, integer |
| 15 | h02_io4 | Cell tower ID | cell_id, integer |
| 16 | h02_io5 | Internal battery percentage | battery_level, integer 0–100 |

Recognize this network-tail family only when message type is **V1**, there
are at least 16 payload fields, MCC is exactly three decimal digits, MNC is
one to three decimal digits, and LAC/cell ID are decimal integers with at most
10 digits and values no greater than 4294967295. Preserve MCC/MNC as strings.

Decode battery from IO5 only when there are **exactly 17 payload fields**.
Missing, blank, negative, fractional, nonnumeric or >100 values do not produce
a battery reading. Zero is a real 0% reading. A four-IO network tail can still
provide network information without battery. Longer unknown V1 tails retain
their raw IO values without treating IO5 as a percentage or using V8 offsets.

**Do not read MNC as battery voltage, LAC as GSM strength, or cell ID as
altitude.** This mistake produced false zero-voltage readings previously.

## SinoTrack V8: eight-IO layout

V8 has its own mapping; IO5 is satellite count, not battery percentage.

| Payload index | Raw sensor | Meaning | Validation / normalization |
|---|---|---|---|
| 12 | h02_io1 | MCC | Integer <=999; retain original string |
| 13 | h02_io2 | MNC | Integer <=999; retain original string |
| 14 | h02_io3 | LAC | Integer <=4294967295 |
| 15 | h02_io4 | Cell ID | Integer <=4294967295 |
| 16 | h02_io5 | Satellites | Integer 0–255 |
| 17 | h02_io6 | GSM signal | Integer 0–31; not automatically dBm |
| 18 | h02_io7 | Battery voltage | Integer 0–255 divided by 10, in volts |
| 19 | h02_io8 | Battery percentage | Integer 0–100 |

Optional V8 values must be 1–10 decimal digits and within the stated bounds.
Invalid or absent optional fields remain null/absent; they do not invalidate
an otherwise usable position. Keep raw `h02_io1`, `h02_io2`, etc. as strings.
A short V8 packet must never switch to V1 battery interpretation.

## Legacy V1/V4 and other message types

The retained generic V1/V4 path uses payload indexes 12=hex IO status,
13=voltage, 14=signal, 15=altitude. That is a separate compatibility layout,
not a universal interpretation of all H02 packets. The V1 network discriminator
above prevents known SinoTrack packets from entering that path. Firmware
ambiguities require a device/model profile and captured samples; do not infer
percent from voltage or map the final field to battery indiscriminately.

`LINK` is separate: after device ID/message type/time, payload indexes
3=satellites, 4=signal, 5=battery percent, then optional steps and turnovers.
The present decoder emits LINK percentage as `battery_pct`. `HTBT` interprets
payload index 2 as voltage in its existing compatibility path. `NBR` is a
cellular-only message, not a GPS position. V5/V6 are not handled by this
deployed location dispatcher; add them only after confirming their layouts.

## Status word: raw flags versus physical ignition

For the recognized SinoTrack V1 network layout and V8, parse the hexadecimal
status into an unsigned 32-bit integer. Bit 0 is the least significant bit.

- Decoded ACC bit: `(status & 0x00000400) != 0` (bit 10).
- Alarm indicators are active-low. Current `alarm_active` is true if any of
  bits 0, 1, 2, 18 or 19 is zero. Preserve raw status for individual alarms.
- Bit 1 is an alarm indicator, not a charging flag.
- GPS validity comes from the A/V field, not a guessed status bit.
- `FFFFFBFF` has ACC bit 10 clear; `FFFFFFFF` has it set.

**A raw ACC bit is not proof the engine is running.** A portable tracker
without an ACC connection cannot provide authoritative physical ignition.
The earlier generic decoder incorrectly used bit 0 as ignition, producing ON
from normal status words. Reading all IO fields did not change the tracker;
recognizing the layout selected the correct status decoder. Historical ON/OFF
labels from the old decoder are not reliable evidence of an ignition event.

For the other application, retain decoded ACC as diagnostic data and expose
physical ignition as unknown/null when the device has no ACC capability.
Do not infer physical ignition merely because GPS indicates movement.

## Portable device motion display

Recognized SinoTrack V1 packets default to motion display automatically:
protocol `h02`, message type `V1`, layout `sinotrack_v1`. This is the owner's
fleet display policy, not a claim that every V1 device lacks an ACC input.
No per-device setting is required for this default. The existing custom
attribute `status_display=motion` remains available for battery devices using
other layouts, including V8. An explicit `status_display=ignition` can retain
ignition display for a verified wired device. Raw ACC/history are not rewritten.

- Valid numeric normalized GPS speed >=3 km/h: Moving.
- Valid numeric speed >=0 and <3 km/h: Stopped.
- Missing, negative or nonfinite speed: Unknown.
- Offline/Pending status still takes priority in the sidebar.
- Label this as last-reported GPS motion. A stale point is not current motion.
- Sidebar, status sorting/clusters, live popup/marker and history point details
  use the same policy. Older history points without layout metadata use the
  device's latest recognized layout for display; recorded ACC is not rewritten.

V8 and legacy H02 packets do not inherit the V1 motion default. API consumers
must honor device capability/profile and the selected display policy rather
than interpreting every `ignition_on` boolean as physical engine status.

## Integration checks and included files

`sinotrack-fixtures.json` contains synthetic packets and expected normalized
values. Test V1 and V8 separately, battery 0/100, invalid/missing percentages,
unknown longer tails, legacy voltage packets, and fragmented/coalesced frames.
Never clamp invalid data into a plausible value or silently default to zero.

The bundle includes `app/protocols/h02.py` and its Routario regression tests
as implementation references. They depend on Routario's schema and protocol
registry; they are not a standalone library for an unrelated application.
The fixtures/specification can be implemented in any language.

This source fix remains uncommitted. Include it in the upstream deployment
branch before a subsequent source deployment replaces the live hotfix.

References:
- [Traccar H02 decoder](https://github.com/traccar/traccar/blob/master/src/main/java/org/traccar/protocol/H02ProtocolDecoder.java)
- [SinoTrack V1 field example](https://www.traccar.org/forums/topic/sinotrack-st-905-h02-protocol-align/)
- [flespi SinoTrack parameter reference](https://flespi.com/protocols/sinotrack)
