# Raw tracker traffic

Administrators can open **Reports → Logs**, select **Raw tracker traffic**, then
**Start capture**. This enables the existing Debug Mode. Incoming TCP chunks and
UDP datagrams appear live with receive time, protocol, peer IP/port, known device
ID, escaped text, and hex. Search by an ID present in the message or the peer IP.
Select **Stop capture** when done; this turns Debug Mode off again.

Capture runs before decoding, so heartbeat, unsupported, malformed, and incomplete
traffic is visible. TCP entries are receive chunks, not guaranteed complete
protocol messages: a frame may span rows or multiple frames may share a row. An
unidentified connection is labelled as such until the decoder identifies it; no
IMEI or GPS values are guessed. Existing parser and command behavior is unchanged.

The view captures future traffic only. It does not recover old packets or SimpleX
SMS replies. The existing 5,000-record memory ring is shared with other runtime
logs; only 1,000 recent records are initially loaded by the page. Restarting the
app or clearing runtime logs removes the captured data. Payloads larger than
4,096 bytes are explicitly marked truncated, with their original byte count.
Raw records are sent only to the existing admin-authenticated log endpoints and
WebSocket; the capture helper does not write payloads to normal/file logs.

No schema migration, provider API call, SMS command, or new public listener is
needed. Deploy the normal tracker application update after review.
