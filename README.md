# K4 engraver

A small Mac tool for the unbranded "K4" USB laser engraver, used here to engrave bank-card-size
anodised metal cards. It replaces the supplied app: draw a card as an SVG, convert it, engrave it.
No dependencies beyond the Python 3 that comes with Apple's Command Line Tools.

<img src="docs/k4-engraver.jpg" width="420" alt="The K4 laser engraver with a finished black metal luggage tag held in front of it">

The K4 with a finished luggage tag, shown with example details.

## Safety

This is a real laser, even though it is sold as a kids' engraver.

- Wear laser safety glasses that suit its wavelength. Bare metal reflects the beam.
- Ventilate the room, and never leave a job running unattended.
- **Pull the power plug in an emergency.** Ctrl-C asks the engraver to stop, but don't rely on it.
- Check the laser dot is out and unplug the engraver before reaching in.

## Is it the same engraver?

It appears as a CH340 serial port (`/dev/cu.usbserial-...`), talks at 921600 baud and reports an
80 x 75 mm bed. Run `python3 k4.py status` to check: it moves nothing. Many similar-looking engravers
use a different protocol. This has been tested on one engraver, with firmware version 3.

## Make a card

```bash
mkdir -p my-cards
cp examples/luggage-tag.svg my-cards/     # then put your details in it
python3 convert.py my-cards/luggage-tag.svg
```

This writes a filled version, a vector version and a PNG of each. **Check the PNGs**: they are drawn
from the exact data the laser will follow.

![Example luggage tag artwork, as the laser will engrave it](docs/luggage-tag.png)

```bash
python3 k4.py frame                               # trace the area to centre the card
python3 k4.py engrave my-cards/luggage-tag.fill   # solid text
python3 k4.py engrave my-cards/luggage-tag.vector # or outlines
```

Engraving asks you to type `burn` first. Finish `frame` with **q** and Enter before engraving, as only
one program can use the engraver at a time.

`my-cards/` is ignored by git, so your personal details stay on your computer.

## Settings that worked

| Card | Filled (about 30 min) | Vector (about 2 min) |
|---|---|---|
| Black anodised | Power 100, depth 20: excellent | Power 100, depth 20: clear lines |
| Pink anodised | Power 100, depth 20: finished | Not tried |
| Green anodised | Not tried | Power 100, depth 20: marks, but low contrast |
| Blue anodised | Not tried | Power 100, depth 20: no visible mark |
| Ordinary card | Power 50, depth 10: dark | Power 50, depth 10: clear |

- Higher depth means slower and hotter. `python3 k4.py strip` burns three lettered test patches.
- Filled is easier to read. Vector is good for drafts and line art.
- Use a flat card and tape it down: a warped one gave misaligned lines.
- Refocus when the card thickness changes.
- Upright designs go in sideways, with the top at the left. They can take 45 minutes filled.

## Files

| File | Purpose |
|---|---|
| `k4.py` | Talks to the engraver |
| `convert.py` | Turns an SVG into engraver files |
| `examples/` | Designs with made-up details |
| `PROTOCOL.md` | The USB protocol, and what was confirmed on the real engraver |
| `tests/test_k4.py` | Rehearses jobs and faults on a simulated engraver |

Run the tests with `python3 tests/test_k4.py`. They need no hardware.

This is an independent project, not connected with the engraver's manufacturer. Use it at your own risk.
