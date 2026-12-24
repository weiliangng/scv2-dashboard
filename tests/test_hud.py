"""Model, geometry and real Qt integration checks; no device connection."""

import argparse
from dataclasses import replace
import math
import os
from pathlib import Path
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6 import QtGui, QtWidgets
from hud import HudAverager, HudPage, bar_geometry, hud_values
from hud_config import HUD_CONFIG, HudConfig
from setup_state import transport_states,GREY,GREEN,AMBER,RED
from unittest.mock import patch
from scv2_dashboard import Dashboard, FIELDS, demo_sample


def sample(**changes):
    return {**demo_sample(0), "vb_mV": 24000, "il_mA": 10000,
            "vc_mV": 26300, "io_mA": -2500, **changes}


class HudModelTests(unittest.TestCase):
    def test_voltage_energy_and_limits(self):
        self.assertAlmostEqual(HUD_CONFIG.capacity_j, 1660.056)
        self.assertEqual(hud_values(sample(vc_mV=5260)).fraction, 0)
        self.assertEqual(hud_values(sample(vc_mV=-30000)).fraction, 0)
        self.assertEqual(hud_values(sample(vc_mV=30000)).fraction, 1)
        half_v = math.sqrt((26.3**2 + 5.26**2) / 2)
        self.assertAlmostEqual(hud_values(sample(vc_mV=round(half_v * 1000))).fraction, .5, places=4)
        self.assertEqual(hud_values(sample(vcap_max_mV=23000)).fraction, 1)

    def test_independent_quantities(self):
        v = hud_values(sample())
        self.assertEqual((v.potential_w, v.current_a), (-160, -2.5))
        self.assertEqual(hud_values(sample(il_mA=0)).potential_w, 80)
        self.assertEqual(hud_values(sample(pset_W=0)).potential_w, -160)
        self.assertEqual(hud_values(sample(io_mA=4000)).energy_j, v.energy_j)
        self.assertEqual(hud_values(sample(io_mA=4000)).potential_w, v.potential_w)
        self.assertEqual(hud_values(sample(can_p=120)).current_a, v.current_a)
        self.assertEqual(hud_values(sample(swen_out=0)).current_a, -2.5)

    def test_twenty_sample_rolling_average(self):
        average = HudAverager(20)
        for index in range(20):
            values = average.add(sample(vc_mV=10_000 + index * 1_000,
                                        vb_mV=10_000, il_mA=index * 100,
                                        io_mA=index * 100))
        self.assertEqual(len(average.samples), 20)
        self.assertEqual(values[:2], (19.5, 9.5))
        self.assertAlmostEqual(values[2], .95)
        values = average.add(sample(vc_mV=30_000, vb_mV=10_000,
                                    il_mA=2_000, io_mA=2_000))
        self.assertEqual(len(average.samples), 20)
        self.assertEqual(values[:2], (20.5, 10.5))
        self.assertAlmostEqual(values[2], 1.05)
        average.reset()
        self.assertEqual(average.add(sample(vc_mV=26_000, vb_mV=20_000,
                                            il_mA=5_000, io_mA=-1_000)),
                         (26.0, 100.0, -1.0))

    def test_sources_and_status(self):
        self.assertIsNone(hud_values(sample(can_p_fresh=0)).potential_w)
        self.assertIsNone(hud_values(sample(can_p_valid=0)).potential_w)
        self.assertIsNone(hud_values(sample(decision=3,mode_req=1)).potential_w)
        self.assertEqual(hud_values(sample(can_e_disabled=1, can_e_valid=0, can_e=777)).budget_w, 80)
        uart = sample(decision=5,uart_p=100, uart_p_valid=1, uart_p_fresh=1,
                      uart_e_valid=1, uart_e_fresh=1)
        self.assertEqual(hud_values(uart).budget_source, "UART")
        self.assertEqual(hud_values({**uart, "uart_e_fresh": 0}).budget_source, "UART")
        self.assertEqual(hud_values(sample(fault_bits=3)).status, 7)
        self.assertEqual(hud_values(sample(fault_bits=0x80, can_p_fresh=0)).status, 0)
        # Protection is the reported decision; never infer a live CAN source.
        self.assertIsNone(hud_values(sample(decision=0, swen_out=0)).potential_w)

    def test_geometry_and_overflow(self):
        full = bar_geometry(1000, 1, 50, 0)
        self.assertGreater(full["power_left"] + full["power_width"], full["origin"] + full["span"])
        low = bar_geometry(1000, .1, -240, -15)
        self.assertLess(low["power_left"], low["origin"])
        empty = bar_geometry(1000, 0, -240, -15)
        self.assertAlmostEqual(empty["power_left"], 0)
        self.assertEqual(empty["current_left"], empty["origin"])
        over = bar_geometry(1000, .1, -480, -30)
        self.assertEqual(low, over)
        self.assertEqual(bar_geometry(1000, .8, 80, 0)["current_width"], 0)
        narrower = bar_geometry(1000, .1, -240, -15, replace(HUD_CONFIG, current_full_scale_a=30))
        self.assertEqual(narrower["power_width"], low["power_width"])
        self.assertEqual(narrower["current_width"], low["current_width"] / 2)

    def test_config_validation(self):
        for changes in ({"current_full_scale_a": 0}, {"cap_cutoff_v": 30},
                        {"bank_capacitance_f": math.nan}, {"power_overlay_span_ratio": 2},
                        {"average_samples": 0}, {"average_samples": 20.0}):
            with self.assertRaises(ValueError):
                HudConfig(**changes)


class HudUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.app.setStyle("Fusion")
        # Windows' offscreen plugin does not discover installed fonts itself.
        font = Path("C:/Windows/Fonts/segoeui.ttf")
        if font.exists():
            QtGui.QFontDatabase.addApplicationFont(str(font))
            cls.app.setFont(QtGui.QFont("Segoe UI", 10))

    def test_missing_stale_and_render(self):
        page = HudPage()
        self.assertIn("Waiting", page.quality.text())
        page.set_sample(sample(), received_at=10)
        page.refresh_quality(10.5)
        self.assertFalse(page.bars.stale)
        page.refresh_quality(11)
        self.assertTrue(page.bars.stale)
        self.assertEqual(page.bars.values.current_a, -2.5)
        page.reset()
        page.set_sample(sample(io_mA=0, swen_out=1))
        self.assertEqual(page.bars.values.current_a, 0)
        self.assertEqual(page.monitor.lights['swen'][1],'ON')
        page.resize(750, 1100)
        page.show()
        self.app.processEvents()
        self.assertFalse(page.grab().isNull())
        page.resize(420, 700)
        self.app.processEvents()
        self.assertFalse(page.grab().isNull())
        if QtGui.QFontDatabase.families():
            self.assertEqual(page.horizontalScrollBar().maximum(), 0)
        page.reset()
        self.assertIsNone(page.bars.values)
        self.assertIsNone(page.monitor.dials['load'].value)
        page.close()

    def test_dashboard_stream_integration(self):
        args = argparse.Namespace(demo=False, transport="serial", baud=115200,
                                  udp_port=14551, port=None, exit_after=None, packet_timeout=3)
        window = Dashboard(args)
        window.poll_timer.stop()
        window.graph_timer.stop()
        window.tabs.setCurrentWidget(window.hud_page)
        data = sample()
        line = ("T1," + ",".join(str(data[f.name]) for f in FIELDS) + "\r\n").encode()
        window.events.put(("packet", line[:100]))
        window.poll_events()
        self.assertIsNone(window.hud_page.received_at)
        window.events.put(("packet", line[100:]))
        window.poll_events()
        self.assertEqual(window.hud_page.bars.values.potential_w, -160)
        self.assertAlmostEqual(window.hud_page.bars.values.energy_j,1660.056)
        self.assertEqual(window.hud_page.monitor.dials['cap'].value,26.3)
        self.assertEqual(window.hud_page.bars.values.current_a,-2.5)
        self.assertEqual(window.hud_page.bars.values.load_w,240)
        window.tabs.setCurrentWidget(window.graphs_page)
        window.refresh_graphs(force=True)
        self.assertEqual(len(window.graph_curves), 6)
        self.assertEqual(window.graph_plots[2].titleLabel.text, "P_Chassis and reported budget")
        self.assertAlmostEqual(window.graph_curves[2].yData[-1], 240.0)
        self.assertAlmostEqual(window.graph_curves[3].yData[-1], 80.0)
        window.hud_page.reset()
        records = []
        for index in range(20):
            averaged = sample(seq=index + 1, vc_mV=10_000 + index * 1_000,
                              vb_mV=10_000, il_mA=index * 100, io_mA=index * 100)
            records.append("T1," + ",".join(str(averaged[f.name]) for f in FIELDS) + "\r\n")
        window.events.put(("packet", "".join(records).encode()))
        window.poll_events()
        self.assertEqual(len(window.hud_page.averager.samples), 20)
        self.assertEqual(window.hud_page.bars.values.voltage_v, 19.5)
        self.assertEqual(window.hud_page.bars.values.load_w, 9.5)
        self.assertAlmostEqual(window.hud_page.bars.values.current_a, .95)
        timestamp = window.hud_page.received_at
        window.events.put(("packet", b"T1,bad\nCLI ready\n"))
        window.poll_events()
        self.assertEqual(window.hud_page.received_at, timestamp)
        window.hud_page.refresh_quality(timestamp + 2)
        self.assertTrue(window.hud_page.bars.stale)
        window.show()
        self.app.processEvents()
        self.assertFalse(window.grab().isNull())
        window.close()

    def test_instruments_follow_bar_cadence_without_per_sample_draws_or_timer(self):
        page=HudPage()
        with patch.object(page.monitor,'update') as instruments,patch.object(page.bars,'update') as bars:
            for i in range(20):page.accumulate_sample(sample(seq=i))
            instruments.assert_not_called();bars.assert_not_called()
            page.set_sample(sample(),already_accumulated=True)
            self.assertEqual(instruments.call_count,bars.call_count)
            self.assertEqual(instruments.call_count,1)
            page.refresh_quality()
            self.assertEqual(instruments.call_count,bars.call_count)
        from PySide6 import QtCore
        self.assertFalse(page.findChildren(QtCore.QTimer))
        self.assertFalse(page.findChildren(QtWidgets.QLineEdit))
        page.close()

    def test_packet_hold_protection_and_stale_lights(self):
        page=HudPage()
        s=sample(decision=4,feedback=3,can_link=1,can_e_fresh=0,held_budget_mW=70000,learn_flags=0)
        page.set_sample(s)
        self.assertEqual(page.monitor.states['can'][0],AMBER)
        self.assertEqual(page.monitor.budget,'70 W')
        self.assertIn('HOLDING BUDGET',page.monitor.source)
        page.set_sample(s|{'fault_bits':2,'fault_latched':1,'swen_out':0})
        self.assertEqual(page.monitor.states['cap'][0],RED)
        self.assertEqual(page.monitor.lights['fault'][2],RED)
        page.refresh_quality(page.received_at+2)
        self.assertTrue(all(d.value is None for d in page.monitor.dials.values()))
        self.assertEqual(page.monitor.states['can'][0],GREY)
        self.assertEqual(page.monitor.lights['swen'][2],GREY)
        page.set_transport_context({'queue_age_ms':1600});page.wireless=True
        page.set_sample(s);self.assertTrue(page.bars.stale)
        page.close()

    def test_bridge_identity_remains_valid_with_fresh_same_boot_stream(self):
        context=dict(using_tcp=True,tcp_up=True,bridge={'boot_id':7},bridge_at=1,stream_boot_id=7)
        self.assertEqual(transport_states(context,True,100)['esp'][0],GREEN)
        self.assertEqual(transport_states(context|{'stream_boot_id':8},True,100)['esp'][0],AMBER)
        self.assertEqual(transport_states(context,False,100)['esp'][0],GREY)

    def test_falstad_power_flow_estimates_and_animation(self):
        import time
        page=HudPage();t0=time.monotonic()
        # Unbounded referee energy (40 J) with falling energy -> P_bat = P_limit - dE/dt
        s1=sample(vb_mV=24000,il_mA=5000,vc_mV=25000,io_mA=1000,can_p=80,can_e=40)
        page.set_sample(s1,received_at=t0)
        self.assertAlmostEqual(page.monitor.branch_power['load'],120.0)
        self.assertAlmostEqual(page.monitor.branch_power['cap'],25.0)
        p0=page.monitor._dot_phase['load']
        s2=sample(vb_mV=24000,il_mA=5000,vc_mV=25000,io_mA=1000,can_p=80,can_e=36)
        page.set_sample(s2,received_at=t0+0.25)
        page.refresh_quality(t0+0.25)
        self.assertIn('referee',page.monitor.branch_power['bat_mode'])
        self.assertGreater(page.monitor.branch_power['bat'],80.0)
        self.assertNotEqual(page.monitor._dot_phase['load'],p0)
        # Bounded referee energy (60 J) -> falls back to summing load + cap
        page.reset()
        page.set_sample(sample(vb_mV=24000,il_mA=5000,vc_mV=25000,io_mA=-1000,can_p=80,can_e=60),received_at=t0+0.5)
        page.refresh_quality(t0+0.5)
        self.assertIn('sum',page.monitor.branch_power['bat_mode'])
        self.assertAlmostEqual(page.monitor.branch_power['bat'],95.0)
        page.close()

if __name__ == "__main__":
    unittest.main()
