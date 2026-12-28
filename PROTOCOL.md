# K4 laser engraver: USB protocol

Decoded from the supplied Mac app (`Laser_ble_64_v2.2.0(230320).dmg`) by reading its code.

**Evidence levels**
- **Confirmed**: seen on the real engraver (speed, status message, checksum).
- **From app code**: what the app sends. Untested unless listed under "Tested on the engraver".
- **Inferred**: a reading of a name or value. Test before relying on it.

## Connection
- CH340 USB serial, 921600 baud (confirmed). On a Mac it appears as `/dev/cu.usbserial-*`
- All multi-byte numbers are big-endian.
- For messages over 1000 bytes, the Mac app writes 1000-byte chunks with an 80 ms pause after each full chunk.

## Message format, computer to engraver
`AB | opcode | length (2 bytes, whole message) | payload | checksum (2 bytes)`

Checksum = sum of all preceding bytes, 16-bit.

## Commands (from app code)

| Opcode | Purpose | Payload | Example |
|---|---|---|---|
| `01` | Query / connect | none | `ab 01 00 06 00 b2` |
| `02` / `03` | Roller on / off | none | |
| `04` | **Preview frame (moves; laser likely on at low power)** | centre X, centre Y, width, height (2 bytes each, in dots) | 20 x 20 mm at centre: `ab 04 00 0e 03 20 02 ee 01 90 01 90 02 f2` |
| `06` | Stop preview | none | `ab 06 00 06 00 b7` |
| `07` | **Stop** (does not stop a preview) | none | `ab 07 00 06 00 b8` |
| `08` | Pause | none | `ab 08 00 06 00 b9` |
| `09` | Resume | none | `ab 09 00 06 00 ba` |
| `0A` | "IAP": firmware update mode. **Do not send** | none | |
| `0B` | Set power and depth | power, depth (1 byte each) | 100 / 10: `ab 0b 00 08 64 0a 01 2c` |
| `0C` | Settings | standby laser power (slider x 2), precision index (1 byte each) | |
| `0D` | Initialise (return to idle before a job) | none | `ab 0d 00 06 00 be` |
| `10` | **Start engraving (laser on)** | none | `ab 10 00 06 00 c1` |
| `11` | **Vector preview (moves; laser likely on)** | list of X, Y points (2 bytes each; the app reduces lists of 1975 or more to 1975) | |
| `16` / `17` | 1064 nm laser on / off (other models) | none | |
| `64` | Job header; engraver then erases its storage | see below | |
| `65` | Job data packet | packet number (2 bytes), up to 4000 data bytes | |
| `67` | Older erase command (inferred) | `00 73` | |
| `69` | Reset | none | |

Depth is `100 - speed slider`, so a higher depth means slower and hotter.

### Tested on the engraver (27 Dec 2026)
- `01` query: status reply in 4 ms.
- `04` preview, 20 x 20 mm at centre 800, 750: previewing flag set in 7 ms. Both positions reported while tracing or just after were on the expected outline (1000, 793 and 670, 550).
- `06` stop preview: previewing flag cleared in 7 ms, but the head then moved to the centre of the box (800, 750). It is **not** an instant halt.
- `07` main stop: **does not stop a preview.** Sent mid-preview, the head kept tracing for the full 2 seconds measured. It does cancel an engraving job (below).
- `06` in more detail: the head finished the side it was on, then went to the centre, and was still after about 0.6 s.
- Preview tracing speed: about 45-50 mm/s.
- Querying status about 10 times a second works during a preview and a job.
- `0B` set power: status confirmed power 0. It was 100 before and has been left at 0.
- `64` / `65` upload: a 10 x 10 mm image (5000 bytes, 2 packets) was accepted as described below.
- `10` start: job ran at power 0, running up to about 5 mm past the top edge to get into position, then line by line from the top, about 0.4 s per line at depth 10.
- `07` main stop during that job: engraving flag cleared by the first reply (0.1 s). The head finished its line, returned to the centre and was still after about 0.5 s.
- After the stopped job the job state stayed at 2, not 0, so `0D` is needed before the next upload. `0D` tested: job state went back to 0 and the head did not move.
- First job at power 20: stopped by the tool after about 0.5 s because its position limit did not allow for the start-up overshoot. Limit since corrected.
- Second job at power 20, depth 10 (10 mm outline): finished in 88 s, no mark on the card.
- Solid 10 x 2 mm bar at power 50, depth 10, after refocusing: marked the card. Stopped at 87% by the tool's own 45 s limit, since corrected.
- Rough job time at depth 10: 0.43 s per line plus 0.004 s per burned dot. Solid areas are about three times slower than nearly empty lines.
- Full cards at power 100, depth 20 (bitmap, 74 x 44 mm): 30 min 24 s on black, 31 min 14 s on pink.
- Vector-only job (image width and height 0) at power 50, depth 10 on scrap card: 23095 dots in 128 outlines finished in 107 s, about 0.0047 s per dot.

## Status message, engraver to computer (confirmed: 28 bytes, about every 1.5 s)

| Byte | Meaning | Example |
|---|---|---|
| 0 | Header `BA` | |
| 1 | Message type: 1 = 28 bytes, 2 = 29 bytes | 1 |
| 2-3 | Length | 28 |
| 4 | Hardware version | 1 |
| 5-6 | Firmware version | 3 |
| 7-8 | Bed width, mm | 80 |
| 9-10 | Bed height, mm | 75 |
| 11-12 | X position | 0 |
| 13-14 | Y position | 0 |
| 15 | Progress | 0 |
| 16 | Depth | 10 |
| 17 | Power | 100 |
| 18 | Standby laser power | 15 |
| 19-20 | Next packet wanted | 0 |
| 21 | Status flags 1 | 0 |
| 22 | Status flags 2 | 0 |
| 23 | Machine type | 1 |
| 24 | Dots per 10 mm | 200 (0.05 mm per dot) |
| 25 | Model | 1 |
| 26-27 | Checksum | OK |

At 0.05 mm per dot, the bed is 1600 x 1500 dots.

**Status flags 1:** `02` paused, `10` engraving, `40` previewing, `80` roller on. The value `01` alone means firmware update mode.

**Status flags 2:** the lowest 3 bits are the job state: 0 idle, 1 erasing (inferred), 2 receiving data, 3 exact meaning unknown. Bits 3-4 are precision; `40` is 1064 nm laser on.

## Engraving job sequence (from app code)
1. If the job state is not 0, send `0D` every 200 ms until it is.
2. Send the `64` header every 100 ms until the state leaves 0.
3. Wait while the state is 1.
4. Send packet 0. While the state is 2, send whichever packet number the status message asks for. Resend after about 2.5 s without a change.
5. When the engraver asks for a packet past the end of the data, send `10` to start.

### `64` header (40 bytes in total)

| Byte | Field |
|---|---|
| 4-5 | Storage blocks: `(34 + image bytes + vector bytes) / 4094 + 1`, integer division |
| 6 | Version, always 1 |
| 7-8, 9-10 | Image centre X, Y |
| 11-12, 13-14 | Image width, height |
| 15-16 | Image data offset, always 34 |
| 17, 18 | Image power, depth |
| 19-20, 21-22 | Vector centre X, Y |
| 23-24, 25-26 | Vector width, height |
| 27-30 | Vector data offset: 34 + image bytes |
| 31, 32 | Vector power, depth |
| 33-36 | Number of vector points |
| 37 | Number of passes |
| 38-39 | Checksum |

### Job data
- **Image:** 1 bit per dot, rows padded to whole bytes, leftmost dot in the highest bit, 1 = burn.
- **Vector:** follows the image data; X, Y for each dot, 2 bytes each, relative to the top left of the vector box. List every dot along the line (neighbours 1 dot apart), not just corners. There are no laser on/off markers.

## Safety
The manual says this is not a toy for children to operate. Use suitable laser safety glasses, ventilation and a non-flammable surface, and never leave it running unattended. Do not rely on the software stop command alone: keep the power plug within reach.
