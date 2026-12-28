#!/usr/bin/env python3
"""Rehearse jobs against a simulated engraver with a fake clock. No hardware: python3 tests/test_k4.py"""
import contextlib
import io
import os
import sys
import unittest
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import convert
import k4


class Clock:
    now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Sim:
    """Behaves like the real engraver; fault is None, power, bounds, silent, refuse or nostart."""

    def __init__(self, clock, fault=None):
        self.clock, self.fault = clock, fault
        self.flags, self.state, self.packet = 0, 2, 0  # a finished job leaves the state at 2
        self.power, self.depth, self.pos = 0, 10, (800, 750)
        self.data, self.header, self.log, self.replies = b"", b"", [], []
        self.started = self.erased = 0

    def status(self):
        ran = self.clock.now - self.started
        if self.flags and ran > 4:
            if self.fault == "silent":
                return []
            if self.fault == "power":
                self.power = 50
            elif self.fault == "bounds":
                self.pos = (1599, 750) if ran > 10 else self.pos
            else:
                self.flags = 0
        if self.state == 1 and self.clock.now > self.erased:
            self.state = 2
        m = (bytes([0xBA, 1, 0, 28, 1, 0, 3, 0, 80, 0, 75]) + b"".join(v.to_bytes(2, "big") for v in self.pos)
             + bytes([0, self.depth, self.power, 15]) + self.packet.to_bytes(2, "big")
             + bytes([self.flags, self.state, 1, 200, 1]))
        return [m + k4.checksum(m)]

    def send(self, name, payload=b""):
        k4.command(name, payload)
        if name != "status":
            self.log.append(name)
        if name == "init":
            self.state = 0
        elif name == "power_depth" and self.fault != "refuse":
            self.power, self.depth = payload
        elif name == "job_header":
            self.header, self.data, self.packet = payload, b"", 0
            self.state, self.erased = 1, self.clock.now + 0.7
        elif name == "job_data":
            assert self.state == 2 and int.from_bytes(payload[:2], "big") == self.packet
            self.data += payload[2:]
            self.packet += 1
        elif name == "start" and self.fault != "nostart":
            self.flags, self.started = 0x10, self.clock.now
        elif name == "stop":
            self.flags = 0
        self.replies += self.status()

    def listen(self, seconds, first_only=False):
        if not self.replies:
            self.clock.sleep(seconds)
            self.replies = self.status()
        else:
            self.clock.sleep(min(seconds, 0.1))
        found, self.replies = [(0, m) for m in self.replies], []
        return found


class Jobs(unittest.TestCase):
    image = bytes(convert.N * 100) + b"\xff" * convert.N * 20 + bytes(convert.N * 760)

    def run_job(self, fault=None, vector=None):
        clock = Clock()
        sim, out = Sim(clock, fault), io.StringIO()
        with mock.patch.object(k4, "time", clock), mock.patch.object(k4.signal, "signal"), \
                contextlib.redirect_stdout(out):
            done = k4.engrave(sim, None if vector else self.image, k4.W, k4.H, 100, 20, vector=vector)
        self.assertEqual(sim.log[-3:], ["stop", "stop_preview", "power_depth"])
        self.assertEqual(sim.flags, 0)
        return done, out.getvalue(), sim

    def test_filled_job(self):
        done, _, sim = self.run_job()
        self.assertTrue(done)
        self.assertEqual((sim.data, sim.power), (self.image, 0))

    def test_vector_job(self):
        points = bytes(range(200)) * 30
        done, _, sim = self.run_job(vector=points)
        self.assertTrue(done)
        self.assertEqual(sim.data, points)
        self.assertEqual(int.from_bytes(sim.header[29:33], "big"), len(points) // 4)

    def test_faults_stop_the_job(self):
        for fault, reason in (("power", "power changed"), ("bounds", "outside the design"),
                              ("nostart", "did not start")):
            with self.subTest(fault):
                done, text, _ = self.run_job(fault)
                self.assertFalse(done)
                self.assertIn(reason, text)

    def test_silent_engraver_stops_the_job(self):
        done, text, _ = self.run_job("silent")
        self.assertFalse(done)
        self.assertIn("stopped replying", text)

    def test_never_starts_without_confirmed_power(self):
        done, text, sim = self.run_job("refuse")
        self.assertFalse(done)
        self.assertNotIn("start", sim.log)


class Other(unittest.TestCase):
    def test_messages(self):
        with contextlib.redirect_stdout(io.StringIO()):
            k4.selftest()

    def test_burn_needs_confirmation(self):
        with mock.patch("builtins.input", return_value=""), contextlib.redirect_stdout(io.StringIO()):
            self.assertRaises(SystemExit, k4.confirm, "a card")

    def test_trace_square(self):
        rows = [bytes(convert.N)] * 10 + [b"\0\xff" + bytes(convert.N - 2)] * 8 + [bytes(convert.N)] * (convert.H - 18)
        paths = convert.trace(b"".join(rows))
        self.assertEqual((len(paths), len(paths[0])), (1, 28))

    def test_wrong_card_size_is_refused(self):
        self.assertRaises(SystemExit, convert.artwork, '<svg viewBox="0 0 100 100"></svg>')


if __name__ == "__main__":
    unittest.main()
