#!/usr/bin/env python3
"""Turn an SVG card design into engraver files (macOS, no dependencies).

  python3 convert.py design.svg

Writes next to the design:
  design.fill     solid artwork, slow (about 30 to 45 minutes)
  design.vector   outlines only, fast (about 2 minutes)
  design-fill.png and design-vector.png, drawn from those files: check them by eye

The SVG viewBox must be a bank-size card in mm: "0 0 85.6 54", or "0 0 54 85.6" for an
upright design (its top goes at the left of the bed). Black burns, white does not. Keep
artwork inside the 74 x 44 mm middle of the card.
"""
import os
import re
import struct
import subprocess
import sys
import tempfile

W, H, N = 1480, 880, 185  # 0.05 mm dots, and bytes per row
X0, Y0 = (85.6 - 74) / 2, (54 - 44) / 2
NEAR = ((1, 0), (0, 1), (-1, 0), (0, -1), (1, 1), (-1, 1), (-1, -1), (1, -1))


def sips(kind, source, target):
    subprocess.run(["sips", "-s", "format", kind, source, "--out", target], check=True, capture_output=True)


def artwork(text):
    """Return the drawing inside the outer <svg>, laid along the bed."""
    m = re.search(r"<svg\b([^>]*)>(.*)</svg>", text, re.S)
    box = m and re.search(r'viewBox\s*=\s*["\']([^"\']*)["\']', m[1])
    size = [float(n) for n in re.split(r"[\s,]+", box[1].strip())] if box else None
    if size == [0, 0, 85.6, 54]:
        return m[2]
    if size == [0, 0, 54, 85.6]:
        return f'<g transform="translate(0 54) rotate(-90)">{m[2]}</g>'
    sys.exit('The SVG needs viewBox="0 0 85.6 54", or "0 0 54 85.6" for an upright design.')


def fill(body):
    """Render to 1 bit per dot, leftmost dot in the highest bit, 1 = burn."""
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">'
           f'<rect width="{W}" height="{H}" fill="#fff"/>'
           f'<g fill="#000" transform="scale(20) translate({-X0} {-Y0})">{body}</g></svg>')
    with tempfile.TemporaryDirectory() as d:
        src, bmp = os.path.join(d, "a.svg"), os.path.join(d, "a.bmp")
        with open(src, "w") as f:
            f.write(svg)
        sips("bmp", src, bmp)
        with open(bmp, "rb") as f:
            b = f.read()
    off, = struct.unpack_from("<I", b, 10)
    w, h, _, bpp = struct.unpack_from("<iiHH", b, 18)
    assert (w, abs(h)) == (W, H) and bpp in (24, 32), (w, h, bpp)
    n, stride, out = bpp // 8, (w * bpp // 8 + 3) & ~3, bytearray()
    for y in range(H):
        row = off + (y if h < 0 else H - 1 - y) * stride
        for x in range(0, W, 8):
            out.append(sum(0x80 >> i for i in range(8) if b[row + (x + i) * n + 1] < 128))
    if not any(out):
        sys.exit("The design is blank inside the 74 x 44 mm area.")
    if any(out[:N]) or any(out[-N:]) or any(out[y * N] & 0x80 or out[y * N + N - 1] & 1 for y in range(H)):
        sys.exit("Artwork touches the edge of the 74 x 44 mm area and would be cut off.")
    return bytes(out)


def nearest(x, y, left):
    for r in range(1, W + H):
        ring = [(x + d, y + s) for d in range(-r, r + 1) for s in (-r, r)] + \
               [(x + s, y + d) for d in range(-r, r + 1) for s in (-r, r)]
        found = [p for p in ring if p in left]
        if found:
            return min(found, key=lambda p: (p[0] - x) ** 2 + (p[1] - y) ** 2)


def trace(data):
    """Return the outlines, each a list of touching dots, in drawing order."""
    lit = {(x, y) for y in range(H) for x in range(W) if data[y * N + x // 8] >> (7 - x % 8) & 1}
    # A thin full-width rule becomes one line through its middle
    count = [0] * (H + 1)
    for _, y in lit:
        count[y] += 1
    rule = []
    for y in range(H + 1):
        if count[y] > 1300:
            rule.append(y)
        elif rule:
            if len(rule) <= 10:
                drop = set(rule) - {rule[len(rule) // 2]}
                lit = {p for p in lit if p[1] not in drop}
            rule = []
    left = {(x, y) for x, y in lit if not {(x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)} <= lit}
    paths, at = [], (0, 0)
    while left:
        at = at if at in left else nearest(*at, left)
        path = []
        while at:
            path.append(at)
            left.discard(at)
            at = next(((at[0] + dx, at[1] + dy) for dx, dy in NEAR if (at[0] + dx, at[1] + dy) in left), None)
        at = path[-1]
        if len(path) > 3:  # skip specks left beside a finished outline
            paths.append(path)
    return paths


def picture(rows, target):
    """Save rows of 1 = burn bits as a black on white PNG."""
    size = (W + 31) // 32 * 4
    img = b"".join(bytes(c ^ 0xFF for c in r).ljust(size, b"\xff") for r in reversed(rows))
    with tempfile.TemporaryDirectory() as d:
        bmp = os.path.join(d, "p.bmp")
        with open(bmp, "wb") as f:
            f.write(b"BM" + struct.pack("<IHHI", 62 + len(img), 0, 0, 62)
                    + struct.pack("<IiiHHIIiiII", 40, W, H, 1, 1, 0, len(img), 20000, 20000, 2, 0)
                    + b"\0\0\0\0\xff\xff\xff\0" + img)
        sips("png", bmp, target)


def main():
    if len(sys.argv) != 2 or not sys.argv[1].endswith(".svg"):
        sys.exit(__doc__)
    base = sys.argv[1][:-4]
    with open(sys.argv[1], encoding="utf-8") as f:
        data = fill(artwork(f.read()))
    points = [p for path in trace(data) for p in path]
    with open(base + ".fill", "wb") as f:
        f.write(data)
    with open(base + ".vector", "wb") as f:
        f.write(b"".join(struct.pack(">HH", *p) for p in points))
    picture([data[y * N:(y + 1) * N] for y in range(H)], base + "-fill.png")
    canvas = [bytearray(N) for _ in range(H)]
    for x, y in points:
        canvas[y][x // 8] |= 0x80 >> x % 8
    picture(canvas, base + "-vector.png")
    print(f"{base}: {sum(bin(c).count('1') for c in data)} filled dots, {len(points)} outline dots")


if __name__ == "__main__":
    main()
