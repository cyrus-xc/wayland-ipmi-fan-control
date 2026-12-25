"""Check local curve interpolation and validation."""
import copy
import unittest
import json
import random
from unittest.mock import patch
from core import HARDWARE, DEFAULT, duty_at, validate, redistribute_weights, policy_temperature, sample_temperatures

class CurveTests(unittest.TestCase):
    def test_interpolation(self):
        self.assertEqual(duty_at([[30, 30], [70, 90], [85, 100]], 50), 60)

    def test_high_temperature_preview(self):
        self.assertEqual(duty_at(DEFAULT['points'], 95), 100)

    def test_decreasing_curve_rejected(self):
        config = copy.deepcopy(DEFAULT)
        config['points'][2][1] = 31
        with self.assertRaises(ValueError):
            validate(config)

class WeightTests(unittest.TestCase):
    def test_equal_redistribution_both_directions(self):
        weights = redistribute_weights(DEFAULT['weights'], 'CPU0', 55)
        self.assertEqual(weights, dict(CPU0=55, CPU1=15, GPU0=15, GPU1=15))
        self.assertEqual(redistribute_weights(weights, 'CPU0', 25), DEFAULT['weights'])

    def test_saturated_peer_and_full_weight(self):
        weights = dict(CPU0=25, CPU1=5, GPU0=30, GPU1=40)
        self.assertEqual(redistribute_weights(weights, 'CPU0', 70),
                         dict(CPU0=70, CPU1=0, GPU0=10, GPU1=20))
        self.assertEqual(redistribute_weights(weights, 'CPU0', 100),
                         dict(CPU0=100, CPU1=0, GPU0=0, GPU1=0))

    def test_repeated_boundary_edits(self):
        randomizer = random.Random(42)
        weights = DEFAULT['weights'].copy()
        for _ in range(100000):
            key = randomizer.choice(HARDWARE)
            value = randomizer.choice([0, 100, randomizer.randrange(10001) / 100])
            weights = redistribute_weights(weights, key, value)
            self.assertEqual(weights[key], value)
            self.assertAlmostEqual(sum(weights.values()), 100, places=8)

    def test_weighted_average(self):
        temps = dict(CPU0=40, CPU1=50, GPU0=60, GPU1=70)
        self.assertEqual(policy_temperature(temps, DEFAULT['weights']), 55)
        self.assertEqual(policy_temperature(temps, dict(CPU0=100, CPU1=0, GPU0=0, GPU1=0)), 40)

    def test_invalid_weights_rejected(self):
        for weights in ({}, dict(CPU0=-1, CPU1=51, GPU0=25, GPU1=25),
                        dict(CPU0=float('nan'), CPU1=25, GPU0=25, GPU1=25),
                        dict(CPU0=20, CPU1=25, GPU0=25, GPU1=25)):
            with self.assertRaises(ValueError):
                validate({**DEFAULT, 'weights': weights})

    def test_physical_devices_sorted_and_grouped(self):
        sensors = {'k10temp-pci-00cb': {'Tctl': {'temp1_input': 50}},
                   'k10temp-pci-00c3': {'Tctl': {'temp1_input': 40}, 'Tccd': {'temp2_input': 42}},
                   'amdgpu-pci-8300': {'edge': {'temp1_input': 60}, 'mem': {'temp2_input': 65}}}
        with patch('core.subprocess.check_output', side_effect=[json.dumps(sensors), '00000000:41:00.0, NVIDIA, 70']):
            reading = sample_temperatures()
        self.assertEqual(reading['temperatures'], dict(CPU0=42, CPU1=50, GPU0=70, GPU1=65))

    def test_missing_device_rejected(self):
        with patch('core.subprocess.check_output', side_effect=['{}', '']):
            with self.assertRaises(ValueError):
                sample_temperatures()

if __name__ == '__main__':
    unittest.main()
