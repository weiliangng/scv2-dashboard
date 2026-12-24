import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from can_status import can_status, feedback_text


class CanStatusTests(unittest.TestCase):
    def setUp(self):
        self.sample = dict(can_link=1,can_bus=1,decision=4,feedback=1,cmd_age_ms=20,
            can_p_valid=1,can_p_fresh=1,can_e_valid=1,can_e_fresh=1,
            can_swen_valid=1,can_swen_fresh=1,can_swen=1,can_e_disabled=0)

    def test_selected_board_policy_phases(self):
        for phase, label in [(1,'P/E FRESH'),(2,'AWAITING COMMAND'),(3,'HOLDING BUDGET'),
                             (4,'ENERGY OFF'),(5,'COMMAND OFF'),(99,'STATE UNKNOWN'),(-1,'STATE UNKNOWN')]:
            with self.subTest(phase=phase):
                result=can_status(self.sample|dict(feedback=phase))
                self.assertTrue(result.link)
                self.assertEqual(result.short,label)
        self.assertFalse(can_status(self.sample|dict(feedback=4,can_e_disabled=1)).warning)

    def test_board_flags_are_authority_even_at_timeout_boundary(self):
        # Host never compares cmd_age_ms with its own copy of the board timeout.
        for age in (299,300,301,10000):
            self.assertEqual(can_status(self.sample|dict(cmd_age_ms=age)).short,'P/E FRESH')
        self.assertEqual(can_status(self.sample|dict(cmd_age_ms=0,feedback=3)).short,'HOLDING BUDGET')

    def test_no_link_stale_and_legacy_rx_evidence(self):
        self.assertEqual(can_status(self.sample|dict(can_link=0,can_bus=1)).short,'NO LINK')
        self.assertIsNone(can_status(self.sample,False).link)
        self.assertEqual(can_status(self.sample,False).short,'UNKNOWN')
        legacy={k:v for k,v in self.sample.items() if k not in ('can_link','feedback','cmd_age_ms')}
        self.assertIn('ACK health unavailable',can_status(legacy).detail)
        self.assertEqual(can_status(legacy|dict(can_bus=0)).short,'NO RX')

    def test_other_source_does_not_override_can_command(self):
        for decision in (0,1,2,3,5,6,7):
            sample=self.sample|dict(decision=decision,feedback=0)
            self.assertEqual(can_status(sample).short,'P/E FRESH')
            self.assertEqual(can_status(sample|dict(can_e_disabled=1,can_e_valid=0)).short,'ENERGY OFF')
            self.assertEqual(can_status(sample|dict(can_p_fresh=0)).short,'COMMAND STALE')
            self.assertEqual(can_status(sample|dict(can_swen=0)).short,'COMMAND OFF')
            self.assertEqual(can_status(sample|dict(can_swen_valid=0)).short,'AWAITING COMMAND')
        self.assertEqual(feedback_text(-1),'Unknown feedback state')


if __name__=='__main__':unittest.main()
