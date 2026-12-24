"""Input-bit permutations must never make the desktop override board decisions."""
import argparse
import itertools
import math
import os
from pathlib import Path
import sys
import unittest
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from PySide6 import QtWidgets
from can_status import can_status, uart_status, reported_budget, reported_energy, source_name
from scv2_dashboard import Dashboard, demo_sample, graph_values
from hud import hud_values
from session_capture import measurement_row


class ReportedInputsTests(unittest.TestCase):
    def test_all_decisions_phases_and_input_flags(self):
        keys=('uart_p_valid','uart_p_fresh','uart_e_valid','uart_e_fresh',
              'can_p_valid','can_p_fresh','can_e_valid','can_e_fresh')
        names=('PROTECTION','IDLE / UVLO','NO SOURCE','MANUAL','CAN','UART','MEASURE','DIRECT GPIO')
        phase_labels=('SOURCE UNAVAILABLE','P/E FRESH','AWAITING COMMAND',
                      'HOLDING BUDGET','ENERGY OFF','COMMAND OFF')
        count=0
        for decision,phase,bits in itertools.product(range(8),range(6),itertools.product((0,1),repeat=8)):
            s=demo_sample(1)|dict(zip(keys,bits))|dict(decision=decision,feedback=phase,
                can_link=1,held_budget_mW=72123,pset_W=17,uart_p=103,uart_e=19,can_p=81,can_e=27)
            self.assertEqual(source_name(s),names[decision])
            self.assertEqual(can_status(s).selected,decision==4)
            self.assertEqual(can_status(s).short,phase_labels[phase] if decision==4 else 'STANDBY')
            self.assertEqual(uart_status(s).short,'SELECTED' if decision==5 else 'NOT SELECTED')
            self.assertEqual(reported_budget(s),72.123 if decision in (4,5) else None)
            source={4:'can',5:'uart'}.get(decision)
            energy=reported_energy(s)
            expected=s[source+'_e'] if source and phase==1 and s[source+'_e_valid'] and s[source+'_e_fresh'] else None
            self.assertEqual(energy,expected)
            count+=1
        self.assertEqual(count,12288)

    def test_no_rearbitration_or_reconstructed_setpoint_across_views(self):
        s=demo_sample(1)|dict(decision=4,mode_req=3,feedback=3,can_link=1,
            held_budget_mW=90000,pset_W=42,uart_p=112,uart_p_valid=1,uart_p_fresh=1,
            uart_e_valid=1,uart_e_fresh=1)
        self.assertEqual(hud_values(s).budget_source,'CAN')
        self.assertEqual(hud_values(s).budget_w,90)
        self.assertEqual(graph_values(s)[3],90)
        self.assertTrue(math.isnan(graph_values(s)[0]))
        row=measurement_row(1,s)
        self.assertEqual(row['actual_pset_W'],42)
        self.assertTrue(math.isnan(row['energy_J']))
        # Neither mode request nor ready UART fields override protection.
        self.assertIsNone(hud_values(s|{'decision':0}).budget_w)

    def test_legacy_missing_fields_and_transport_staleness(self):
        s=demo_sample(1)
        self.assertIsNone(can_status(s).link)
        self.assertIn('ACK health unavailable',can_status(s).detail)
        self.assertEqual(can_status(s).short,'SELECTED')
        self.assertIsNone(reported_budget(s|{'can_p_fresh':0}))
        self.assertEqual(can_status(s,False).short,'UNKNOWN')
        self.assertEqual(uart_status(s,False).short,'UNKNOWN')
        for value in (-1,99,None):
            self.assertEqual(source_name(s|{'decision':value}),'UNKNOWN')

    def test_hud_keeps_request_output_and_setpoint_separate(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        w=Dashboard(argparse.Namespace(demo=False,exit_after=None,transport='serial',
            baud=115200,port=None,udp_port=14551,tcp_host='127.0.0.1',tcp_port=8881,packet_timeout=3))
        try:
            for decision,request,output in itertools.product((4,5),(0,1),(0,1)):
                s=demo_sample(1)|dict(decision=decision,feedback=3,can_link=1,held_budget_mW=90000,
                    pset_W=42,swen_req=request,swen_out=output)
                w.consume_sample(s)
                monitor=w.hud_page.monitor
                self.assertEqual(monitor.budget,'90 W')
                self.assertEqual(monitor.arb_power,'90 W')
                self.assertIn('applied setpoint 42 W',monitor.detail)
                self.assertEqual(monitor.lights['swen'][1],'ON' if output else 'OFF')
                self.assertIn(f'SWEN request {request}; output',monitor.detail)
        finally:
            w.close();app.processEvents()


if __name__=='__main__':unittest.main()
