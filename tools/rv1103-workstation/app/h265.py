"""Decode the middleware's framed H.265, preserving source timestamps."""
from fractions import Fraction
from pathlib import Path
import socket
import struct
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent / "vendor"))
WIRE = struct.Struct("<IHHIIQ")


def parse_header(header):
    if len(header) != WIRE.size:
        raise ValueError("H.265 帧头不完整")
    magic, version, size, payload, sequence, ns = WIRE.unpack(header)
    if magic != 0x35363248 or version != 1 or size != WIRE.size or not 0 < payload <= 4*1024*1024:
        raise ValueError("H.265 帧头版本或长度不兼容")
    return payload, sequence, ns


def frames(host, port=8840):
    import av
    decoder = av.CodecContext.create("hevc", "r")
    decoder.thread_count = 2
    decoder.thread_type = "SLICE"
    decoded = False
    with socket.create_connection((host, port), timeout=5) as sock:
        sock.settimeout(3)
        def exact(size):
            data = bytearray(size)
            view = memoryview(data)
            pos = 0
            while pos < size:
                count = sock.recv_into(view[pos:])
                if not count:
                    raise ConnectionError("H.265 视频连接关闭")
                pos += count
            return data
        while True:
            payload, seq, ns = parse_header(exact(WIRE.size))
            packet = av.Packet(exact(payload))
            packet.pts = packet.dts = ns
            packet.time_base = Fraction(1, 1000000000)
            try:
                images = decoder.decode(packet)
            except av.error.InvalidDataError:
                if decoded: raise
                continue  # A late subscriber must wait for the next keyframe.
            for image in images:
                if (image.width, image.height) != (2304, 1296):
                    raise ValueError("视频不是要求的 2304×1296 分辨率")
                decoded = True
                pts = int(image.pts * image.time_base * 1000000000) if image.pts is not None else ns
                yield dict(width=image.width, height=image.height, sequence=seq,
                           monotonic_ns=pts, pixel_format="RGB24", transport="H.265 hardware / TCP",
                           raw_sensor_data=False, encoded_bytes=payload, arrival=time.monotonic(),
                           image=image.to_image())
