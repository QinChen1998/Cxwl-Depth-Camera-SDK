"""Common command line for the capture examples."""
import argparse
import os
from pathlib import Path
import time

from cxwl_depth import Camera


def arguments(description):
    parser = argparse.ArgumentParser(description=description)
    device = parser.add_mutually_exclusive_group(required=True)
    device.add_argument("--id", dest="device_id", help="Saved device ID")
    device.add_argument("--sn", dest="product_sn", help="Product S/N from a fresh USB scan")
    default = Path(__file__).resolve().parents[2] / "SDK" / ("bin" if os.name == "nt" else "lib")
    parser.add_argument("--runtime", default=os.getenv("CXWL_DEPTH_RUNTIME", str(default)))
    parser.add_argument("--registry", help="Optional path to devices.json")
    parser.add_argument("--mode", type=int, choices=range(1, 7), default=1)
    return parser


def open_camera(args, **kwargs):
    return Camera(device_id=args.device_id, product_sn=args.product_sn,
                  runtime=args.runtime, registry=args.registry, mode=args.mode, **kwargs)


def events(camera, seconds=30):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        event = camera.read(500)
        if event is not None:
            yield event
    raise TimeoutError("Timed out waiting for camera data")
