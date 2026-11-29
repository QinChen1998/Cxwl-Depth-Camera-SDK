"""Manual display-space alignment; never modifies sensor samples."""
import math
from protocol import usable
from view_geometry import native_to_view, rotated_shape

DEFAULTS = dict(scale_x=1.0, scale_y=1.0, offset_x=0.0, offset_y=0.0,
                angle=0.0, opacity=0.8, edge_mm=100.0)
LIMITS = dict(scale_x=(0.05, 4), scale_y=(0.05, 4), offset_x=(-200, 200),
              offset_y=(-200, 200), angle=(-180, 180), opacity=(0, 1), edge_mm=(1, 10000))

def validate(parameters):
    result = {}
    for key, (low, high) in LIMITS.items():
        value = float(parameters[key])
        if not math.isfinite(value) or not low <= value <= high:
            raise ValueError('%s 必须在 %s..%s 之间' % (key, low, high))
        result[key] = value
    return result

def nearest_frame(frames, timestamp, max_delta_ms=200):
    if not frames:
        return None
    frame = min(frames, key=lambda f: abs(f['monotonic_ns']-timestamp))
    return frame if abs(frame['monotonic_ns']-timestamp) <= max_delta_ms*1e6 else None

def edges(frame, degrees=0, mirror=False, threshold_mm=100):
    """Depth discontinuities between two usable zones, normalized in oriented ToF space.

    Keep the strongest 512 boundaries to bound UI work even for noisy 48x32 data.
    Invalid-to-valid boundaries are deliberately not inferred as object edges.
    """
    rows, cols = frame['rows'], frame['cols']
    height, width = rotated_shape(rows, cols, degrees)
    good = usable(frame, frame['config']['threshold'])
    found = []
    for r in range(rows):
        for c in range(cols):
            i = r*cols+c
            if not good[i]:
                continue
            for nr, nc in ((r, c+1), (r+1, c)):
                if nr >= rows or nc >= cols:
                    continue
                j = nr*cols+nc
                jump = abs(frame['distance_mm'][i]-frame['distance_mm'][j])
                if not good[j] or jump < threshold_mm:
                    continue
                a, b = native_to_view(r,c,rows,cols,degrees,mirror), native_to_view(nr,nc,rows,cols,degrees,mirror)
                if a[0] == b[0]:
                    x = max(a[1],b[1])/width
                    segment = (x, a[0]/height, x, (a[0]+1)/height)
                else:
                    y = max(a[0],b[0])/height
                    segment = (a[1]/width, y, (a[1]+1)/width, y)
                found.append((jump, segment))
    return [s for _,s in sorted(found, key=lambda item:item[0], reverse=True)[:512]]

def project(segment, size, parameters):
    """Independent XY scale then clockwise rotation around RGB center; offsets in percent."""
    w, h = size
    theta = math.radians(parameters['angle'])
    co, si = math.cos(theta), math.sin(theta)
    result = []
    for x,y in zip(segment[::2], segment[1::2]):
        x, y = (x-.5)*w*parameters['scale_x'], (y-.5)*h*parameters['scale_y']
        result.extend((co*x-si*y+w*(.5+parameters['offset_x']/100),
                       si*x+co*y+h*(.5+parameters['offset_y']/100)))
    return result
