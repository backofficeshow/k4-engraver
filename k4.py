#!/usr/bin/env python3
"""Drive a K4 laser engraver over USB (macOS, no dependencies).

  python3 k4.py selftest           check message building and decoding, no hardware
  python3 k4.py status             ask for status and print it
  python3 k4.py stop               stop a job or preview, then print status
                                   (NOT an emergency stop: use the power plug)
  python3 k4.py frame              MOVES THE HEAD, LOW-POWER LASER: trace the 74 x 44 mm
                                   design area so you can centre the card
  python3 k4.py strip              BURNS: test patches A (power 80, depth 10),
                                   B (100, 10) and C (100, 20)
  python3 k4.py engrave FILE       BURNS: a .fill or .vector file made by convert.py

Options for engrave: --power 0-100 (default 100), --depth 1-100 (default 20).
Add --yes to strip or engrave to skip the safety question.

Only the commands in COMMANDS can be sent. See PROTOCOL.md.
"""
import argparse
import errno
import fcntl
import glob
import os
import select
import signal
import struct
import subprocess
import sys
import termios
import time

BAUD = 921600
IOSSIOSPEED = 0x80085402  # macOS ioctl for non-standard serial speeds
W, H = 1480, 880  # design area in 0.05 mm dots: 74 x 44 mm
COMMANDS = {"status": 0x01, "preview": 0x04, "stop_preview": 0x06, "stop": 0x07, "power_depth": 0x0B,
            "init": 0x0D, "start": 0x10, "job_header": 0x64, "job_data": 0x65}


def checksum(data):
    return (sum(data) & 0xFFFF).to_bytes(2, "big")


def command(name, payload=b""):
    body = bytes([0xAB, COMMANDS[name]]) + struct.pack(">H", 6 + len(payload)) + payload
    return body + checksum(body)


def take_messages(buf):
    """Return (valid messages, unused bytes)."""
    found = []
    while True:
        start = buf.find(0xBA)
        if start < 0:
            return found, b""
        buf = buf[start:]
        if len(buf) < 4:
            return found, buf
        size = {1: 28, 2: 29}.get(buf[1])
        if size is None or int.from_bytes(buf[2:4], "big") != size:
            buf = buf[1:]
            continue
        if len(buf) < size:
            return found, buf
        msg = buf[:size]
        if checksum(msg[:-2]) == msg[-2:]:
            found.append(msg)
            buf = buf[size:]
        else:
            buf = buf[1:]


def decode(m):
    flags = m[21]
    names = [n for bit, n in ((0x02, "paused"), (0x10, "engraving"),
                              (0x40, "previewing"), (0x80, "roller on")) if flags & bit]
    return {
        "firmware": int.from_bytes(m[5:7], "big"),
        "bed_mm": (int.from_bytes(m[7:9], "big"), int.from_bytes(m[9:11], "big")),
        "position_raw": (int.from_bytes(m[11:13], "big"), int.from_bytes(m[13:15], "big")),
        "progress": m[15], "depth": m[16], "power": m[17], "standby_laser": m[18],
        "activity": ", ".join(names) or ("idle" if flags == 0 else f"unknown 0x{flags:02x}"),
        "job_state": m[22] & 7,
    }


class Engraver:
    def __init__(self, port):
        self.buf = b""
        try:
            self.fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        except OSError as err:
            if err.errno == errno.EBUSY:
                sys.exit("Another program is using the engraver. Is the frame command still open? "
                         "Press q then Enter there, then try again. Nothing was sent.")
            raise
        try:
            fcntl.ioctl(self.fd, termios.TIOCEXCL)
            a = termios.tcgetattr(self.fd)
            a[0] = a[1] = a[3] = 0
            a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
            a[4] = a[5] = termios.B9600  # replaced by the ioctl below
            termios.tcsetattr(self.fd, termios.TCSANOW, a)
            fcntl.ioctl(self.fd, IOSSIOSPEED, struct.pack("L", BAUD))
            time.sleep(0.1)
            termios.tcflush(self.fd, termios.TCIFLUSH)
        except Exception:
            os.close(self.fd)
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        os.close(self.fd)

    def send(self, name, payload=b""):
        msg = command(name, payload)
        for i in range(0, len(msg), 1000):  # same pacing as the supplied app
            if i:
                time.sleep(0.08)
            part, deadline = msg[i:i + 1000], time.monotonic() + 2
            while part:
                if time.monotonic() > deadline:
                    raise OSError("command was only partly sent")
                if select.select([], [self.fd], [], 0.1)[1]:
                    try:
                        part = part[os.write(self.fd, part):]
                    except BlockingIOError:
                        pass
        return msg

    def listen(self, seconds, first_only=False):
        """Return [(seconds since start, message)]."""
        start, out = time.monotonic(), []
        while (left := start + seconds - time.monotonic()) > 0:
            if not select.select([self.fd], [], [], min(left, 0.05))[0]:
                continue
            try:
                self.buf += os.read(self.fd, 4096)
            except BlockingIOError:
                continue
            msgs, self.buf = take_messages(self.buf)
            out += [(round(time.monotonic() - start, 3), m) for m in msgs]
            if out and first_only:
                break
        return out


def find_port():
    ports = glob.glob("/dev/cu.usbserial-*") + glob.glob("/dev/cu.wchusbserial*")
    if len(ports) != 1:
        sys.exit(f"Expected one USB serial port, found {ports or 'none'}. Is the engraver plugged in?")
    return ports[0]


def outline(size):
    """1 bit per dot, 1 = burn: a one-dot-wide square outline."""
    edge = bytearray(size // 8)
    edge[0], edge[-1] = 0x80, 0x01
    full = b"\xff" * (size // 8)
    return full + bytes(edge) * (size - 2) + full


def job_header(image, x, y, w, h, power, depth):
    end = 34 + len(image)
    box = struct.pack(">4H", x, y, w, h)
    return (struct.pack(">HB", end // 4094 + 1, 1) + box + struct.pack(">HBB", 34, power, depth)
            + box + struct.pack(">IBBIB", end, power, depth, 0, 1))


def vector_header(points, x, y, w, h, power, depth):
    """Vector-only job: no image, then 4 bytes per dot, relative to the box's top left."""
    return (struct.pack(">HB4HHBB", (34 + len(points)) // 4094 + 1, 1, x, y, 0, 0, 34, power, depth)
            + struct.pack(">4HIBBIB", x, y, w, h, 34, power, depth, len(points) // 4, 1))


def in_bounds(x, y, cx, cy, w, h, elapsed, origin=(800, 750), settle=3):
    """For the first few seconds, also allow travel from origin and the run past the top edge (5 mm seen)."""
    left, right, top, bottom = cx - w // 2, cx + w // 2, cy - h // 2, cy + h // 2
    if elapsed < settle:
        left, right = min(left, origin[0]), max(right, origin[0])
        top, bottom = min(top - 200, origin[1]), max(bottom, origin[1])
    return left - 15 <= x <= right + 15 and top - 15 <= y <= bottom + 15


def estimate(image, w, h, depth=10):
    """Seconds, fitted to six measured runs (4-10 mm wide, depth 10 and 20). Blank rows are skipped."""
    total, n = 0, w // 8
    for y in range(h):
        row = int.from_bytes(image[y * n:(y + 1) * n], "big")
        if row:
            span = row.bit_length() - (row & -row).bit_length() + 1
            total += 0.12 + 0.00155 * span + (0.0028 + 0.000115 * depth) * bin(row).count("1")
    return total


def selftest():
    assert command("status").hex() == "ab01000600b2"
    assert command("stop").hex() == "ab07000600b8"
    assert command("stop_preview").hex() == "ab06000600b7"
    assert command("preview", struct.pack(">4H", 800, 750, 400, 400)).hex() == "ab04000e032002ee0190019002f2"
    assert command("preview", struct.pack(">4H", 800, 750, 1480, 880)).hex()[:24] == "ab04000e032002ee05c80370"
    image = outline(200)
    msg = command("job_header", job_header(image, 800, 750, 200, 200, 0, 10))
    assert len(image) == 5000 and len(msg) == msg[3] == 40
    assert msg[4:7] == b"\x00\x02\x01" and msg[17] == msg[31] == 0 and msg[37] == 1
    assert msg[27:31] == (5034).to_bytes(4, "big")
    assert in_bounds(799, 750, 680, 750, 80, 40, 0.1) and not in_bounds(799, 750, 680, 750, 80, 40, 4)
    assert all(len(lettered_patch(c)) == 980 for c in LETTERS)
    msg = command("job_header", vector_header(bytes(40), 800, 750, 1480, 880, 50, 10))
    assert len(msg) == 40 and msg[27:31] == (34).to_bytes(4, "big") and msg[33:38] == bytes([0, 0, 0, 10, 1])
    # Start-up positions recorded from the power-0 run and the aborted run
    for i, (x, y) in enumerate([(800, 749), (848, 700), (898, 651), (899, 624), (899, 626), (899, 598),
                                (899, 572), (899, 593), (899, 619), (899, 644), (884, 650)]):
        assert in_bounds(x, y, 800, 750, 200, 200, i * 0.1)
    assert not in_bounds(899, 572, 800, 750, 200, 200, 4) and not in_bounds(1200, 750, 800, 750, 200, 200, 1)
    assert not in_bounds(800, 400, 800, 750, 200, 200, 1) and not in_bounds(800, 900, 800, 750, 200, 200, 1)
    assert 80 < estimate(outline(200), 200, 200) < 96       # measured 88 s
    assert 46 < estimate(b"\xff" * 1000, 200, 40) < 54      # 87% took 45 s
    assert 20 < estimate(b"\xff" * 400, 80, 40) < 26        # measured 23 s
    assert 30 < estimate(lettered_patch("A"), 80, 98) < 36  # measured 33 s
    assert 33 < estimate(lettered_patch("C"), 80, 98, 20) < 39  # measured 35 s
    real = bytes.fromhex("ba 01 00 1c 01 00 03 00 50 00 4b 00 00 00 00 00 0a 64 0f"
                         "00 00 00 00 01 c8 01 02 bd")
    msgs, rest = take_messages(b"\x00\xba\x07" + real + real[:5])
    assert msgs == [real] and rest == real[:5]
    assert take_messages(real[:-1] + b"\x00")[0] == []
    d = decode(real)
    assert d["bed_mm"] == (80, 75) and d["power"] == 100 and d["activity"] == "idle"
    print("selftest passed")


def wait_state(e, ok, seconds, what, resend=None):
    """Wait for a status whose job state passes ok(); return it decoded."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if resend:
            e.send(*resend)
        for _, m in e.listen(0.1 if resend else 0.5, first_only=not resend):
            if ok(m[22] & 7):
                return m
    raise RuntimeError(f"timed out: {what}")


def upload(e, image, header):
    m = wait_state(e, lambda s: s != 0, 5, "job header not accepted", ("job_header", header))
    print("header accepted, job state", m[22] & 7)
    m = wait_state(e, lambda s: s != 1, 20 + len(image) / 4000, "storage erase")
    packets = [image[i:i + 4000] for i in range(0, len(image), 4000)]
    wanted, sent, sent_at, deadline = 0, None, 0, time.monotonic() + 25 + len(image) / 2000
    while wanted < len(packets):
        if time.monotonic() > deadline:
            raise RuntimeError("timed out: data upload")
        if wanted != sent or time.monotonic() - sent_at > 2.5:
            e.send("job_data", struct.pack(">H", wanted) + packets[wanted])
            sent, sent_at = wanted, time.monotonic()
            print("sent packet", wanted, len(packets[wanted]), "bytes")
        for _, m in e.listen(0.5, first_only=True):
            if m[22] & 7 == 2:
                asked = int.from_bytes(m[19:21], "big")
                if asked not in (sent, sent + 1):
                    raise RuntimeError(f"engraver asked for packet {asked} after {sent}")
                wanted = asked
    print("upload complete, job state", m[22] & 7)


def track(e, label, seconds):
    """Poll status about 10 times a second and print each position."""
    print(label)
    start, out = time.monotonic(), []
    while time.monotonic() - start < seconds:
        e.send("status")
        for _, m in e.listen(0.1):
            d = decode(m)
            out.append(d)
            print(f"  +{time.monotonic() - start:.2f}s {d['activity']}, {d['position_raw']}")
    return out


def moving(samples):
    return any(d["activity"] != "idle" for d in samples[-3:]) or \
        len({d["position_raw"] for d in samples[-5:]}) > 1


def engrave(e, image, w, h, power, depth, cx=800, cy=750, vector=None):
    """Run one job and watch it to the end. Give image for a filled job, or vector for outlines."""
    before = e.listen(3.5)
    if not before or before[-1][1][21]:
        sys.exit("Engraver is not reporting idle. Nothing was sent.")
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: sys.exit("terminated"))
    finished = False
    try:
        e.send("init")
        for _, m in e.listen(0.3)[-1:]:
            print("after reset:", decode(m))
        wait_state(e, lambda s: s == 0, 5, "reset to idle", ("init",))
        print("job state is 0")
        e.send("power_depth", bytes([power, depth]))
        if vector:
            image, header = vector, vector_header(vector, cx, cy, w, h, power, depth)
            guess = len(vector) / 4 * (0.00423 + 0.00004 * depth)  # fitted to depth 10 and 20
        else:
            header = job_header(image, cx, cy, w, h, power, depth)
            guess = estimate(image, w, h, depth)
        limit = guess * 2 + 60  # only a backstop: stopping early would spoil the piece
        settle = 3 + (w + h) / 400  # a big design takes longer to reach its first line
        print(f"estimated {guess / 60:.1f} min (filled cards take up to 20% longer), will stop itself at {limit / 60:.0f} min")
        upload(e, image, header)
        e.send("status")
        now = e.listen(1)
        if not now or (now[-1][1][17], now[-1][1][16]) != (power, depth):
            raise RuntimeError("engraver does not confirm the power and depth, so the job was not started")
        print(f"engraver confirms power {power}, depth {depth}; starting")
        origin = decode(now[-1][1])["position_raw"]
        e.send("start")
        start = heard = shown = time.monotonic()
        running = False
        while not finished:
            now = time.monotonic()
            if now - start > limit:
                raise RuntimeError("job took too long")
            if now - heard > 5:
                raise RuntimeError("engraver stopped replying")
            if not running and now - start > 8:
                raise RuntimeError("job did not start")
            e.send("status")
            for _, m in e.listen(0.1):
                heard, d = time.monotonic(), decode(m)
                x, y = d["position_raw"]
                if d["power"] != power:
                    raise RuntimeError(f"power changed to {d['power']}")
                if not in_bounds(x, y, cx, cy, w, h, heard - start, origin, settle):
                    raise RuntimeError(f"head outside the design at {x}, {y}")
                if "engraving" in d["activity"]:
                    running = True
                elif running:
                    finished = True
                if heard - shown > (30 if guess > 300 else 5) or finished:
                    shown = heard
                    print(f"  {heard - start:5.1f}s {d['activity']}, {x}, {y}, progress {d['progress']}")
    except RuntimeError as err:
        print("ABORTED:", err)
    finally:
        try:
            e.send("stop")
        finally:
            e.send("stop_preview")
    time.sleep(1)
    e.send("power_depth", bytes([0, depth]))
    after = track(e, "final check, power set back to 0", 1)
    print("final:", after[-1] if after else "no reply")
    if not after or moving(after):
        sys.exit("WARNING: not confirmed still. Pull the power plug.")
    print("FINISHED" if finished else "NOT FINISHED")
    return finished


LETTERS = {"A": (0x0E, 0x11, 0x11, 0x1F, 0x11, 0x11, 0x11), "B": (0x1E, 0x11, 0x11, 0x1E, 0x11, 0x11, 0x1E),
           "C": (0x0E, 0x11, 0x10, 0x10, 0x10, 0x11, 0x0E)}


def lettered_patch(letter):
    """80 x 98 dots: a solid 4 x 2 mm patch with a 2 mm tall letter underneath."""
    rows = [(1 << 80) - 1] * 40 + [0] * 16
    for bits in LETTERS[letter]:
        wide = sum(0x3F << (6 * i) for i in range(5) if bits >> i & 1)  # each font dot = 6 x 6
        rows += [wide << 25] * 6
    return b"".join(n.to_bytes(10, "big") for n in rows)


def strip(e):
    for letter, cx, power, depth in (("A", 680, 80, 10), ("B", 800, 100, 10), ("C", 920, 100, 20)):
        print(f"== {letter}: power {power}, depth {depth}")
        if not engrave(e, lettered_patch(letter), 80, 98, power=power, depth=depth, cx=cx, cy=870):
            sys.exit("Strip stopped early.")


def frame(e, w=W, h=H, seconds=20):
    cx, cy = 800, 750
    before = e.listen(3.5)
    if not before or before[-1][1][21]:
        sys.exit("Engraver is not reporting idle. Nothing was sent.")
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: sys.exit("terminated"))
    print(f"Traces the {w / 20:.0f} x {h / 20:.0f} mm design area. Laser glasses on.")
    while True:
        print(f"\nHANDS CLEAR, then press Enter to trace for {seconds} seconds (q + Enter to finish): ", end="", flush=True)
        answer = os.read(0, 100)  # empty = terminal closed; anything but plain Enter = finish
        if not answer or answer.strip():
            break
        problem = None
        try:
            e.send("preview", struct.pack(">4H", cx, cy, w, h))
            print("TRACING. Keep hands out. Press Enter to stop early.", flush=True)
            start = heard = time.monotonic()
            while time.monotonic() - start < seconds and not problem:
                if select.select([0], [], [], 0)[0]:
                    os.read(0, 100)
                    break
                e.send("status")
                for _, m in e.listen(0.1):
                    heard, (x, y) = time.monotonic(), decode(m)["position_raw"]
                    if heard - start > 2 and (abs(x - cx) > w // 2 + 15 or abs(y - cy) > h // 2 + 15):
                        problem = f"head outside the area at {x}, {y}"
                if time.monotonic() - heard > 2:
                    problem = "engraver stopped replying"
        finally:
            try:
                e.send("stop_preview")
            finally:
                e.send("stop")
        still, last, deadline = 0, None, time.monotonic() + 8
        while still < 5 and time.monotonic() < deadline:
            e.send("status")
            for _, m in e.listen(0.1):
                d = decode(m)
                still = still + 1 if d["activity"] == "idle" and d["position_raw"] == last else 0
                last = d["position_raw"]
        if problem or still < 5:
            sys.exit(f"WARNING: {problem or 'head not confirmed still'}. Pull the power plug before reaching in.")
        print("Stopped. Check the laser dot is out, then move the card.")
    print("Finished.")


def load(path):
    """Return (image, vector); one of them is None."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as err:
        sys.exit(f"Cannot read {path}: {err.strerror}")
    if path.endswith(".fill"):
        if len(data) != W // 8 * H or not any(data):
            sys.exit(f"{path} is not a filled design made by convert.py.")
        return data, None
    if path.endswith(".vector"):
        if not data or len(data) % 4 or not all(x < W and y < H for x, y in struct.iter_unpack(">HH", data)):
            sys.exit(f"{path} is not a vector design made by convert.py.")
        return None, data
    sys.exit("Give a .fill or .vector file. Make one with: python3 convert.py design.svg")


def confirm(what):
    print(f"About to BURN {what}.\nGlasses on, card flat and taped down, hands clear, plug within reach.")
    if input('Type "burn" to start: ').strip().lower() != "burn":
        sys.exit("Nothing was sent.")


def number(low, high):
    def check(text):
        if not text.isdigit() or not low <= int(text) <= high:
            raise argparse.ArgumentTypeError(f"must be {low} to {high}")
        return int(text)
    return check


def report(e, action):
    before = e.listen(3.5)
    print("before:", decode(before[-1][1]) if before else "no message")
    # The main stop alone does not end a preview, so send both.
    for name in (("stop_preview", "stop") if action == "stop" else (action,)):
        e.send(name)
    after = e.listen(3.5)
    if not after:
        sys.exit("No valid message after the command.")
    print("after: ", decode(after[-1][1]))


def main():
    p = argparse.ArgumentParser(usage=__doc__, add_help=False)
    p.add_argument("action", choices=["selftest", "status", "stop", "frame", "strip", "engrave"])
    p.add_argument("file", nargs="?")
    p.add_argument("--power", type=number(0, 100), default=100)
    p.add_argument("--depth", type=number(1, 100), default=20)
    p.add_argument("--yes", action="store_true")
    a = p.parse_args()
    if (a.action == "engrave") != bool(a.file):
        p.error("engrave needs one file; the other actions take none")
    if a.action == "selftest":
        return selftest()
    if a.action == "engrave":
        image, vector = load(a.file)
    if a.action in ("engrave", "strip") and not a.yes:
        confirm(f"{a.file} at power {a.power}, depth {a.depth}" if a.file else "three test patches, up to power 100")
    with Engraver(find_port()) as e:
        if a.action in ("status", "stop"):
            report(e, a.action)
        elif a.action == "frame":
            frame(e)
        else:
            # Keep the Mac awake until this program ends
            subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
            print("Ctrl-C stops the job. Pull the plug in an emergency.")
            if a.action == "strip":
                strip(e)
            elif not engrave(e, image, W, H, a.power, a.depth, vector=vector):
                sys.exit(1)


if __name__ == "__main__":
    main()
