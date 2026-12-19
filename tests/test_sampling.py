"""No simulator required. Use monitor responses from either side of an edge."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'MCP'))
import gpio_sample

ODR, MODER, PF9 = 0x40021414, 0x40021400, 1 << 9
ADDR = {name: 0x20000000 + i * 4 for i, name in enumerate(
    ('sent', 'received', 'gaps', 'failures', 'transitions', 'automatic', 'rt_tick'))}


class SamplingTests(unittest.TestCase):
    def sample(self, responses):
        expected = [ADDR['transitions'], ODR, ADDR['rt_tick'], MODER,
                    ADDR['sent'], ADDR['received'], ADDR['gaps'], ADDR['failures'],
                    ADDR['automatic'], ODR, ADDR['transitions']]

        def read(request):
            self.assertEqual(request, expected)
            self.assertLessEqual(len(request), 12)
            return responses.pop(0)

        return gpio_sample.read_stable(read, ADDR, ODR, MODER)

    def test_first_edge_resamples_the_entire_row(self):
        # A new counter value must not be paired with the previous latch.
        torn = [3, 0, 1204, 1 << 18, 6, 6, 0, 0, 1, PF9, 4]
        stable = [4, PF9, 1211, 1 << 18, 7, 7, 0, 0, 1, PF9, 4]
        data, retries = self.sample([torn, stable])
        self.assertEqual(retries, 1)
        self.assertEqual(data[ODR], PF9)
        self.assertEqual(data[ADDR['transitions']], 4)
        self.assertEqual(data[ADDR['rt_tick']], 1211)
        self.assertEqual(data[ADDR['sent']], 7)

    def test_watch_both_the_pin_and_the_counter(self):
        stable = [4, PF9, 1230, 1 << 18, 6, 6, 0, 0, 1, PF9, 4]
        pin_only = [4, 0, *stable[2:]]
        count_only = [3, *stable[1:]]
        other_bit = [4, PF9 | 2, *stable[2:]]
        data, retries = self.sample([pin_only, count_only, other_bit])
        self.assertEqual(retries, 2)
        self.assertTrue(data[ODR] & PF9)

    def test_unstable_requests_are_bounded(self):
        attempts = [[3, 0, 1204, 1 << 18, 6, 6, 0, 0, 1, PF9, 4]] * 5
        with self.assertRaisesRegex(RuntimeError, 'every monitor read'):
            self.sample(attempts)
        self.assertEqual(len(attempts), 1)

    def test_incomplete_monitor_reply_fails(self):
        with self.assertRaisesRegex(RuntimeError, 'Incomplete'):
            self.sample([[4, 0, 1210]])

    def test_pin_and_counter_parity(self):
        def pair(a, b):
            return gpio_sample.counts_agree([
                {'pf9': a[0], 'flips': a[1]}, {'pf9': b[0], 'flips': b[1]}])
        self.assertFalse(pair((0, 4), (1, 4)))
        self.assertFalse(pair((0, 4), (0, 5)))
        self.assertFalse(pair((1, 4), (0, 3)))
        self.assertTrue(pair((0, 3), (1, 4)))
        # Independent timing verification must still reject skipped flips.
        self.assertTrue(pair((0, 3), (0, 5)))


if __name__ == '__main__':
    unittest.main()
