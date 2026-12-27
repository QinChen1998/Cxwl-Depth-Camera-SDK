"""Exercise the installed Windows C/C++ examples using one explicitly selected camera."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import struct
import subprocess

from PIL import Image

from customer_sdk import digest, ensure, load, save


def run(args):
    runtime = args.runtime.resolve(strict=True)
    registry = args.registry.resolve(strict=True)
    target = args.output.resolve()
    ensure(not target.is_relative_to(runtime.parent.parent), 'Keep observations outside the runtime tree')
    profile = load(registry)
    selected = profile['active']
    device, = profile['devices']
    serial = os.environ.get('CXWL_DEPTH_USB_SERIAL', '').lower()
    ensure(re.fullmatch('[0-9a-f]{16}', serial) and device['serial'].lower() == serial
           and selected and device['id'] == selected, 'Use one matching saved USB device')
    target.mkdir(parents=True)
    report = dict(dll=digest(runtime/'CxwlDepthSdk.dll'), apps={}, passed=False)

    def progress():
        save(target/'samples.json', report)

    def launch(name, *arguments):
        path = runtime/f'CxwlDepth{name}.exe'
        proc = subprocess.run([path, *arguments], cwd=target,
                              env=dict(os.environ, QT_PLUGIN_PATH=str(runtime),
                                       CXWL_DEPTH_SAMPLE_STORE=str(registry)),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=170)
        (target/(name+'.log')).write_bytes(proc.stdout+b'\n'+proc.stderr)
        report['apps'][name] = dict(sha=digest(path), rc=proc.returncode)
        progress()
        ensure(proc.returncode == 0, f'{name} failed ({proc.returncode})')
        print(name, 'completed', flush=True)
        return proc.stdout.decode('utf-8', 'replace').strip()

    output = launch('QuickStart', 'board')
    ensure('2304 x 1296 RGB8' in output and '48 x 32 radial metres' in output, 'RGB/ToF formats')
    launch('PointCloud', '-Out', str(target))
    with (target/'depth.pgm').open('rb') as depth:
        ensure(depth.readline().strip() == b'P5' and depth.readline().startswith(b'#')
               and depth.readline().strip() == b'48 32' and int(depth.readline()) == 65535, 'Depth header')
        payload = depth.read()
    ensure(len(payload) == 3072, 'Invalid depth size')
    mm = [x for x, in struct.iter_unpack('>H', payload) if x]
    header, rows = (target/'cloud.ply').read_text(encoding='ascii').split('end_header\n', 1)
    radii = [math.hypot(*map(float, line.split())) for line in rows.splitlines()]
    positive = [d for d in radii if round(d*4000) >= 2]
    ensure(all(math.isfinite(d) and d > 0 for d in radii)
           and f'element vertex {len(radii)}\n' in header and len(mm) == len(positive) > 0, 'Cloud size')
    report.update(pointcloud_valid_points=len(radii), pgm_nonzero_points=len(mm),
                  max_radial_error_m=max(abs(x/1000-y) for x, y in zip(mm, positive)))
    ensure(report['max_radial_error_m'] < 0.00051, 'PGM and PLY differ')
    progress()
    ensure('Owned depth 48x32, 1536 points' in launch('CppQuickStart'), 'C++ sample')
    report['cpp_points'] = 1536
    name = target/'overlay.png'
    output = launch('RgbdOverlay', '--save', str(name))
    with Image.open(name) as image:
        ensure(image.size == (2304, 1296) and image.format == 'PNG', 'Overlay dimensions')
        image.verify()
    count = re.search(r'(\d+) projected points', output)
    ensure(count and 0 < int(count[1]) <= 1536, 'Overlay needs valid projected points')
    report['rgbd_projected_points'] = int(count[1])
    progress()
    if args.imu:
        for name in ('Imu', 'CppImu'):
            line = launch(name, str(runtime), str(registry), selected)
            match = re.search(r'RGB (\d+) frames, ToF (\d+) frames, IMU (?:source )?([\d.]+) Hz, (\d+) samples, (\d+) gaps', line)
            ensure(match, 'Missing IMU statistics')
            data = dict(rgb=int(match[1]), depth=int(match[2]), hz=float(match[3]),
                        samples=int(match[4]), gaps=int(match[5]))
            report['apps'][name].update(data)
            progress()
            ensure(min(data['rgb'], data['depth']) > 0 and data['hz'] >= 1704
                   and data['samples'] >= 3456 and data['gaps'] == 0, 'IMU statistics outside limits')
    report['passed'] = True
    progress()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('runtime', 'registry', 'output'):
        parser.add_argument('--'+key, type=Path, required=True)
    parser.add_argument('--imu', action='store_true')
    run(parser.parse_args())
