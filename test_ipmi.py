"""Verify global IPMI commands and fault protection without hardware writes."""
import copy
import unittest
from unittest.mock import patch
from core import DEFAULT
from ipmi_daemon import Controller, set_duty, restore_auto

class Tests(unittest.TestCase):
    def test_all_fans_selector_and_decimal_command(self):
        with patch('ipmi_daemon.ipmi') as run:
            set_duty(80)
        self.assertEqual(run.call_count, 6)
        self.assertEqual([call.args[-1] for call in run.call_args_list], ['0xb8','0xb9','0xba','0xbb','0xbc','0xbd'])
        self.assertEqual(run.call_args.args[:-1], ('raw','0x2e','0x10','0x0a','0x3c','0x00','64','1','0xcc'))

    def test_maximum_avoids_firmware_ff_regression(self):
        with patch('ipmi_daemon.ipmi') as run:
            set_duty(100)
        self.assertTrue(all(call.args[-2] == '0xfc' for call in run.call_args_list))

    def test_invalid_duty_never_sends_command(self):
        with patch('ipmi_daemon.ipmi') as run:
            for duty in (-1,101,True,50.5):
                with self.assertRaises(ValueError): set_duty(duty)
            run.assert_not_called()

    def test_restore_auto_command(self):
        with patch('ipmi_daemon.ipmi') as run: restore_auto()
        self.assertEqual(run.call_args.args[-4:], ('64','0','0','0'))

    def controller(self):
        with patch('ipmi_daemon.CONFIG') as path:
            path.exists.return_value=False
            return Controller()

    def test_sensor_failure_forces_full_speed(self):
        c=self.controller()
        with patch('ipmi_daemon.sample_temperatures',side_effect=ValueError('GPU missing')), patch('ipmi_daemon.set_duty') as duty, patch('ipmi_daemon.ipmi',return_value='RPM'):
            c.tick()
        duty.assert_called_once_with(100)
        self.assertEqual(c.duty,100)
        self.assertIsNotNone(c.state['error'])

    def test_all_fans_follow_weighted_temperature(self):
        c=self.controller()
        reading={'temperatures':dict(zip(('CPU0','CPU1','GPU0','GPU1'), (40,50,60,70))),
                 'sensors':[('cpu0',40),('cpu1',50),('gpu0',60),('gpu1',70)]}
        with patch('ipmi_daemon.sample_temperatures',return_value=reading), patch('ipmi_daemon.set_duty') as duty, patch('ipmi_daemon.ipmi',return_value='RPM'):
            c.tick()
        duty.assert_called_once_with(59)
        self.assertEqual(c.state['policy_temperature'],55)

    def test_zero_weight_hot_sensor_still_forces_full_speed(self):
        c=self.controller()
        c.config['weights'] = dict(CPU0=0, CPU1=100, GPU0=0, GPU1=0)
        reading={'temperatures':dict(CPU0=95,CPU1=40,GPU0=40,GPU1=40),
                 'sensors':[('cpu0',95),('cpu1',40),('gpu0',40),('gpu1',40)]}
        with patch('ipmi_daemon.sample_temperatures',return_value=reading), patch('ipmi_daemon.set_duty') as duty, patch('ipmi_daemon.ipmi',return_value='RPM'):
            c.tick()
        duty.assert_called_once_with(100)

    def test_apply_persists_weights_and_status_returns_them(self):
        c = self.controller()
        weights = dict(CPU0=100, CPU1=0, GPU0=0, GPU1=0)
        reading = {'temperatures':dict(CPU0=40,CPU1=50,GPU0=60,GPU1=70),
                   'sensors':[('cpu0',40),('cpu1',50),('gpu0',60),('gpu1',70)]}
        with patch('ipmi_daemon.sample_temperatures', return_value=reading), patch('ipmi_daemon.save_json') as save, patch('ipmi_daemon.set_duty') as duty, patch('ipmi_daemon.ipmi', return_value='RPM'):
            result = c.command({'action':'apply', 'points':DEFAULT['points'], 'weights':weights})
        self.assertEqual(save.call_args.args[1]['weights'], weights)
        self.assertEqual(result['weights'], weights)
        self.assertEqual(result['policy_temperature'], 40)
        duty.assert_called_once_with(42)

    def test_disabled_mode_does_not_override_automatic(self):
        c=self.controller();c.config['enabled']=False
        with patch('ipmi_daemon.sample_temperatures',side_effect=ValueError('missing')), patch('ipmi_daemon.set_duty') as duty, patch('ipmi_daemon.ipmi',return_value='RPM'):
            c.tick()
        duty.assert_not_called()

if __name__ == '__main__': unittest.main()
