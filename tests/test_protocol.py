"""Byte-layout tests for the TT RGB Plus HID replies.

The fixtures are real replies captured from a `264a:233a` SWAFAN EX LEDFanBox
with three fans on ports 1-3 and nothing on ports 4-5.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tt_rgb_plus as tt


class FakeHidDevice:
    """Stands in for hid.device(); replays a canned reply per request."""

    def __init__(self, replies):
        self.replies = replies
        self.written = []
        self._pending = None

    def write(self, data):
        # data[0] is the report ID, the command starts at data[1].
        key = tuple(data[1:4])
        self.written.append(list(data))
        self._pending = self.replies[key]
        return len(data)

    def read(self, length, timeout_ms=0):
        reply = self._pending
        self._pending = None
        return list(reply) + [0] * (length - len(reply))

    def close(self):
        pass


def make_controller(replies):
    family = tt.known_family(0x233A)
    info = tt.ControllerInfo(
        path=b"fake",
        vendor_id=tt.THERMALTAKE_VID,
        product_id=0x233A,
        product_string="LEDFanBox",
        serial_number=None,
        family=family,
    )
    ctrl = object.__new__(tt.TTController)
    ctrl.info = info
    ctrl.dev = FakeHidDevice(replies)
    return ctrl


class FanDataLayoutTest(unittest.TestCase):
    def test_fan_data_reads_status_speed_and_rpm_past_the_command_echo(self):
        # Reply echoes [0x33, 0x51, port], then status, speed, rpm little-endian.
        ctrl = make_controller({(0x33, 0x51, 0x01): [0x33, 0x51, 0x01, 0xFF, 0x3C, 0x67, 0x05]})

        status, speed, rpm = ctrl.fan_data(1)

        self.assertEqual(status, 0xFF)
        self.assertEqual(speed, 60)
        self.assertEqual(rpm, 1383)

    def test_fan_data_reports_zero_rpm_for_an_empty_port(self):
        ctrl = make_controller({(0x33, 0x51, 0x04): [0x33, 0x51, 0x04, 0xFF, 0x3C, 0x00, 0x00]})

        _status, _speed, rpm = ctrl.fan_data(4)

        self.assertEqual(rpm, 0)

    def test_fan_data_rpm_is_little_endian_across_the_byte_boundary(self):
        ctrl = make_controller({(0x33, 0x51, 0x01): [0x33, 0x51, 0x01, 0xFF, 0x64, 0x2C, 0x0A]})

        _status, speed, rpm = ctrl.fan_data(1)

        self.assertEqual(speed, 100)
        self.assertEqual(rpm, 2604)


class FirmwareLayoutTest(unittest.TestCase):
    def test_firmware_reads_the_version_past_the_command_echo(self):
        ctrl = make_controller({(0x33, 0x50, 0x00): [0x33, 0x50, 0x05, 0x00, 0x01]})

        self.assertEqual(ctrl.firmware(), (5, 0, 1))


if __name__ == "__main__":
    unittest.main()


class RecordingSleeper:
    """Captures the delays a caller asks for instead of actually waiting."""

    def __init__(self):
        self.delays = []

    def __call__(self, seconds):
        self.delays.append(seconds)


class HoldRefreshTest(unittest.TestCase):
    """The LEDFanBox reverts to its hardware rainbow a few seconds after the
    last command, so a colour only persists while it is refreshed."""

    def test_hold_refresh_resends_the_colour_to_every_port_each_round(self):
        replies = {
            (0x32, 0x52, port): [0x32, 0x52, 0xFC, port, 0x3C, 0x7D, 0x05]
            for port in (1, 2)
        }
        ctrl = make_controller(replies)
        sleeper = RecordingSleeper()

        def apply_once():
            for port in (1, 2):
                ctrl.set_rgb(port, 255, 0, 0, 1)

        tt.hold_refresh(apply_once, interval=2.0, rounds=3, sleeper=sleeper)

        self.assertEqual(len(ctrl.dev.written), 6)
        ports_written = [frame[3] for frame in ctrl.dev.written]
        self.assertEqual(ports_written, [1, 2, 1, 2, 1, 2])

    def test_hold_refresh_waits_the_configured_interval_between_rounds(self):
        sleeper = RecordingSleeper()

        tt.hold_refresh(lambda: None, interval=1.5, rounds=4, sleeper=sleeper)

        self.assertEqual(sleeper.delays, [1.5, 1.5, 1.5, 1.5])

    def test_hold_refresh_stops_cleanly_on_keyboard_interrupt(self):
        calls = []

        def apply_once():
            calls.append(1)
            if len(calls) == 2:
                raise KeyboardInterrupt

        rounds_done = tt.hold_refresh(apply_once, interval=0.1, sleeper=RecordingSleeper())

        self.assertEqual(rounds_done, 1)


class HoldCliTest(unittest.TestCase):
    def test_set_rgb_accepts_hold_with_a_default_interval(self):
        args = tt.build_parser().parse_args(["set-rgb", "red", "--hold"])

        self.assertTrue(args.hold)
        self.assertEqual(args.hold_interval, 2.0)

    def test_set_rgb_effect_accepts_hold(self):
        args = tt.build_parser().parse_args(["set-rgb-effect", "pulse", "fast", "--hold"])

        self.assertTrue(args.hold)
