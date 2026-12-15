# SinoTrack / H02 commands

These are documented protocol formats, not confirmation that every SinoTrack
model accepts them. Select a format only after checking the model's firmware or
observing its command traffic. The V1/V8 location message type does **not** select
a command dialect. The database currently has no hardware model recorded for the
six H02 tracker records inspected.

## Presets

Open a device's **Commands** tab and select a preset. The server inserts the
tracker ID and, where required, the current UTC time. Commands use the existing
TCP connection; a sleeping/offline tracker must reconnect before delivery.

| Option | Packet example (synthetic ID/time) | Reference |
| --- | --- | --- |
| Reporting interval, H02 S71 | `*HQ,1234567890,S71,010203,22,30#` | Traccar H02 encoder |
| Reporting interval, alternate D1 | `*HQ,1234567890,D1,010203,30#` | Traccar H02 alternative encoder |
| Moving interval, XT firmware | `*HQ,1234567890,XT,30#` | HuaSunTeK reference §10 |
| Stopped interval, NXT firmware | `*HQ,1234567890,NXT,300#` | HuaSunTeK reference §10 |
| Request location, CR firmware | `*HQ,1234567890,CR#` | HuaSunTeK reference §2 |
| Read settings, INFO firmware | `*HQ,1234567890,INFO#` | HuaSunTeK reference §19 |
| Restart, CQ firmware | `*HQ,1234567890,CQ#` | HuaSunTeK reference §12 |

The interval field accepts whole seconds: 5–3600 for S71/D1/XT, 10–7200 for
NXT. The S71/D1 bounds are conservative app limits, not a manufacturer guarantee.
No firmware format is selected automatically. Invalid input is rejected rather
than silently replaced with a 30-second interval.

Previous generic H02 presets were unreliable: S20 is relay/engine control in the
references, not interval control, and D1 is an interval variant rather than a
verified restart command. Unverified APN, arm/disarm and output presets are no
longer advertised. Confirmed firmware-specific commands can still be saved using
**Custom Command**, entering the command body only (no device ID or framing).

## Dashboard shortcuts

Right-click a device card, long-press for 550 ms on a touch screen, or tap its
**⋮** button. Movement, scrolling, release, or a second touch cancels a pending
long press. Keyboard users can focus a card and press Shift+F10.

**Rename** and **Send command** open the selected tracker's existing management
modal, with the name field or Commands tab selected. These shortcuts respect the
existing management, device-view, edit, and command permissions; they grant none.
The command link opens a form and does not send anything automatically.

**Show address** opens the tracker popup and uses its existing Mapbox lookup.
It is unavailable until a valid position exists. **Show geofences** lists and
maps device-specific geofences plus global geofences, using the existing API's
owner/company/admin visibility. A persistent map label identifies the device
filter; **Clear filter** restores the normal geofence view.

## Delivery and confirmation

Preview and dispatch accept the same JSON fields, with the device ID supplied by
the server. The dispatcher now includes that ID, fixing commands that previously
remained pending because H02 encoding returned no bytes.

**Queued** means stored for delivery; **Sent** means written to the socket, not
that the tracker applied the setting. H02 command responses are typically V4
packets, whose command-result layouts are not yet handled by this application's
acknowledgment path. Use the existing admin raw-traffic capture to inspect the
response and subsequent reporting cadence before declaring a model verified.
No live commands were sent during implementation.

Before deploying, inspect/cancel obsolete pending commands so enabling the fixed
sender does not unexpectedly deliver previously queued restart/custom commands.
Old interval requests without an explicit format are rejected by the new encoder.

## Sources

- [Traccar H02 command encoder](https://github.com/traccar/traccar/blob/master/src/main/java/org/traccar/protocol/H02ProtocolEncoder.java)
- [Traccar H02 wire-format tests](https://github.com/traccar/traccar/blob/master/src/test/java/org/traccar/protocol/H02ProtocolEncoderTest.java)
- [HuaSunTeK platform communication protocol, v1.0.5 (2017)](https://www.traccar.org/protocol/5013-h02/GPS+Tracker+Platform+Communication+Protocol-From+Winnie+HuaSunTeK-V1.0.5-2017.pdf)
- [SinoTrack manufacturer manuals](https://www.sinotrackgps.com/manual-download)

The manufacturer's ST-905/915/925 manual documents SMS setup and battery sleep
modes. It does not establish which TCP command dialect a particular unit accepts.
