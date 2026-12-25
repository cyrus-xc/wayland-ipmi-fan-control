"""Temperature sampling and curve evaluation for the IPMI controller."""
from __future__ import annotations
import json
import math
import os
from pathlib import Path
import subprocess

STATE = Path(os.environ.get('XDG_CONFIG_HOME', str(Path.home() / '.config'))) / 'gigabyte-fan-control'
HARDWARE = ('CPU0', 'CPU1', 'GPU0', 'GPU1')
DEFAULT = {'points': [[30, 35], [45, 45], [60, 65], [75, 85], [85, 100]],
           'weights': dict.fromkeys(HARDWARE, 25.0)}


def save_json(path, data):
    """Atomically replace a private state file."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_suffix('.tmp')
    with open(tmp, 'w', encoding='utf-8', opener=lambda p, f: os.open(p, f, 0o600)) as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
    tmp.replace(path)


def validate(config):
    """Validate a local temperature-to-duty curve."""
    validate_weights(config['weights'])
    points = config['points']
    if len(points) < 2:
        raise ValueError('至少需要两个温度点')
    previous = (-1, 0)
    for temperature, duty in points:
        if not all(math.isfinite(v) for v in (temperature, duty)):
            raise ValueError('曲线必须是有限数值')
        if not (0 <= temperature <= 110 and 0 <= duty <= 100):
            raise ValueError('温度范围 0–110°C，占空比范围 0–100%')
        if temperature <= previous[0] or duty < previous[1]:
            raise ValueError('温度必须递增，转速不能随温度升高而降低')
        previous = temperature, duty
    if points[-1][1] != 100 or points[-1][0] > 90:
        raise ValueError('最后一个点必须在不高于 90°C 时达到 100%')


def duty_at(points, temperature):
    """Calculate the target duty percentage from the curve."""
    if temperature >= 90:
        return 100
    for index, (temp, duty) in enumerate(points):
        if temperature <= temp:
            if index == 0:
                return int(math.ceil(duty))
            t0, d0 = points[index - 1]
            return int(math.ceil(d0 + (duty - d0) * (temperature - t0) / (temp - t0)))
    return 100


def validate_weights(weights):
    if set(weights) != set(HARDWARE):
        raise ValueError('权重必须包含 CPU0、CPU1、GPU0、GPU1')
    if any(type(v) not in (int, float) or not math.isfinite(v) or not 0 <= v <= 100
           for v in weights.values()):
        raise ValueError('权重必须是 0–100 的有限数值')
    if not math.isclose(sum(weights.values()), 100, abs_tol=1e-8):
        raise ValueError('权重总和必须为 100%')


def redistribute_weights(weights, hardware, value):
    """Share a change equally, excluding peers once they reach zero."""
    validate_weights(weights)
    if hardware not in HARDWARE or not math.isfinite(value) or not 0 <= value <= 100:
        raise ValueError('无效的硬件或权重')
    result = dict(weights)
    delta = weights[hardware] - value
    result[hardware] = value
    peers = [key for key in HARDWARE if key != hardware]
    while peers:
        share = delta / len(peers)
        exhausted = [key for key in peers if result[key] + share < 0]
        if not exhausted:
            for key in peers:
                result[key] += share
            break
        for key in exhausted:
            delta += result[key]
            result[key] = 0.0
            peers.remove(key)
    result = {key: min(100.0, max(0.0, weight)) for key, weight in result.items()}
    validate_weights(result)
    return result


def policy_temperature(temperatures, weights):
    validate_weights(weights)
    if set(temperatures) != set(HARDWARE) or any(
            not math.isfinite(v) or not 0 <= v <= 130 for v in temperatures.values()):
        raise ValueError('四路硬件温度缺失/异常')
    return sum(temperatures[key] * weights[key] / 100 for key in HARDWARE)


def sample_temperatures():
    """Group sensors per physical device, ordered by PCI address."""
    sensors = json.loads(subprocess.check_output(['sensors', '-j'], timeout=4))
    cpu, gpu = {}, {}
    for name, chip in sorted(sensors.items()):
        target = cpu if name.startswith(('k10temp-', 'coretemp-')) else gpu if name.startswith(('nouveau-', 'amdgpu-')) else None
        if target is None:
            continue
        values = [(f'{name} / {label}', float(value))
                  for label, entries in chip.items() if isinstance(entries, dict)
                  for key, value in entries.items()
                  if key.startswith('temp') and key.endswith('_input')]
        if not values:
            raise ValueError(f'{name} 温度缺失')
        if target is gpu:
            slot = name.rsplit('-', 1)[-1]
            device = f'0000:{slot[:-2]}:0{slot[-2]}.{slot[-1]}'
        else:
            device = name
        target[device] = values
    output = subprocess.check_output(
        ['nvidia-smi', '--query-gpu=pci.bus_id,name,temperature.gpu',
         '--format=csv,noheader,nounits'], timeout=4, text=True)
    for line in output.splitlines():
        address, name, temperature = [part.strip() for part in line.split(',')]
        domain, bus, slot = address.lower().split(':')
        address = f'{int(domain, 16):04x}:{bus}:{slot}'
        gpu[address] = [(f'{address} / {name}', float(temperature))]
    if len(cpu) != 2 or len(gpu) != 2:
        raise ValueError('需要 CPU0、CPU1、GPU0、GPU1 四路硬件温度')
    detail = [item for group in (cpu, gpu) for values in group.values() for item in values]
    if not all(math.isfinite(v) and 0 <= v <= 130 for _, v in detail):
        raise ValueError('CPU 或 GPU 温度异常')
    temperatures = {f'{kind}{index}': max(v for _, v in values)
                    for kind, group in (('CPU', cpu), ('GPU', gpu))
                    for index, (_, values) in enumerate(sorted(group.items()))}
    detail = [(f'{kind}{index} / {name}', value)
              for kind, group in (('CPU', cpu), ('GPU', gpu))
              for index, (_, values) in enumerate(sorted(group.items()))
              for name, value in values]
    return {'temperatures': temperatures, 'sensors': detail}
