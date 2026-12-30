"""Fixed-plane RGB/ToF registration. No sensor I/O or frame re-pairing."""
from dataclasses import dataclass
import math
from statistics import median

from alignment import project, validate
from protocol import usable
from view_geometry import native_to_view, rotated_shape, rotate_image


@dataclass(frozen=True)
class Edge:
    segment: tuple
    axis: int  # normal along x (0) or y (1)
    strength: float

    @property
    def midpoint(self):
        x, y, u, v = self.segment
        return (x+u)*.5, (y+v)*.5


def _oriented(frame, degrees, mirror):
    h, w = frame["rows"], frame["cols"]
    rows, cols = rotated_shape(h, w, degrees)
    data = [None]*(rows*cols)
    if not frame.get("signal_present") or not frame.get("signal"):
        raise ValueError("请开启光子强度并应用采集配置")
    for i, good in enumerate(usable(frame, frame["config"]["threshold"])):
        raw = frame["signal"][i]
        if good and raw:
            # TMF8829 DS001140 §8.2.9. Only decode the compact representation
            # here. Keep the original raw code in the GUI, exports and packets.
            strength = (raw & 0x7fff)*256 if raw & 0x8000 else raw
            if strength:
                r, c = native_to_view(i//w, i%w, h, w, degrees, mirror)
                data[r*cols+c] = math.log1p(strength)
    return data, cols, rows


def _edges(data, w, h):
    # A missing return is not a dark pixel. Require a measured value on both sides.
    for i, a in enumerate(data):
        if a is None:
            continue
        r, c = divmod(i, w)
        for axis, step, inside in ((0, 1, c+1<w), (1, w, r+1<h)):
            if not inside or data[i+step] is None:
                continue
            jump = abs(a-data[i+step])
            if jump < .24:
                continue
            x, y = (c+1)/w, (r+1)/h
            seg = (x,r/h,x,y) if axis == 0 else (c/w,y,x,y)
            yield Edge(seg, axis, jump)


def contours(frame, degrees, mirror):
    if not frame.get("signal_present") or not frame.get("signal"):
        return []
    items = _edges(*_oriented(frame, degrees, mirror))
    return [e.segment for e in sorted(items, key=lambda e:-e.strength)[:160]]


def _stable_map(frames, context):
    deg = int(context["tof_rotation"].rstrip("°"))
    arrays = []
    for frame in frames:
        data, w, h = _oriented(frame, deg, context["tof_mirror"])
        arrays.append(data)
    levels = []
    for values in zip(*arrays):
        samples = [v for v in values if v is not None]
        if len(samples) >= 4:
            level = median(samples)
            if median(abs(x-level) for x in samples) < .20:
                levels.append(level)
                continue
        levels.append(None)
    valid = [v for v in levels if v is not None]
    if len(valid) < max(16, w*h*.12):
        raise ValueError("稳定的光强测点太少，请固定目标并检查距离、SNR 和遮挡")
    # Keep both orientations and avoid letting a single textured patch dominate.
    bins = {}
    selected = []
    for edge in sorted(_edges(levels,w,h), key=lambda e:-e.strength):
        x, y = edge.midpoint
        key = edge.axis, int(x*7), int(y*7)
        if bins.get(key,0) < 3:
            bins[key] = bins.get(key,0)+1
            selected.append(edge)
    for axis in (0,1):
        coords = [e.midpoint[axis] for e in selected if e.axis == axis]
        if len(coords)<4 or max(coords)-min(coords)<.16:
            raise ValueError("光强轮廓不足。请让两路都看见目标的左右及上下边界，建议使用大块、不对称的明暗图案")
    return levels,w,h,selected


def _field(image):
    """Unsigned RGB edge responses. Visible and IR contrast can be inverted."""
    from PIL import Image, ImageFilter
    w, h = image.size
    buf = image.filter(ImageFilter.GaussianBlur(1.05)).tobytes()
    horizontal, vertical = bytearray(w*h), bytearray(w*h)
    for y in range(1,h-1):
        for i in range(y*w+1,y*w+w-1):
            horizontal[i] = abs(buf[i+1]-buf[i-1])
            vertical[i] = abs(buf[i+w]-buf[i-w])
    fields = []
    for raw, step in ((horizontal,1),(vertical,w)):
        ordered = sorted(raw)
        if ordered[int(.995*len(raw))] < 9:
            raise ValueError("RGB 轮廓太弱，请改善照明或增加目标与背景的对比度")
        scale = max(16,ordered[int(.975*len(raw))])
        response = Image.frombytes("L",(w,h),bytes(raw)).point(
            [max(0,min(255,round((x-4)*255/scale))) for x in range(256)])
        # Subtract responses on either side to discount dense texture.
        def ridge(radius):
            blurred = response.filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.GaussianBlur(radius)).tobytes()
            distance = 6 if radius>1 else 4
            stride = distance*step
            length = w if step==1 else h
            values = []
            for i,v in enumerate(blurred):
                position = i%w if step==1 else i//w
                before = blurred[i-stride] if position>=distance else 0
                after = blurred[i+stride] if position+distance<length else 0
                values.append(v-.35*(before+after))
            return values
        fields.append((ridge(1.9),ridge(.75)))
    return tuple(zip(*fields))


def _points(features, per_axis):
    groups = [[e for e in features if e.axis==k][:per_axis] for k in (0,1)]
    points = []
    for group in groups:
        weight = sum(min(e.strength,1.3) for e in group)
        for e in group:
            x,y = e.midpoint
            points.append((x-.5,y-.5,e.axis,min(e.strength,1.3)/weight*.5))
    return points


def _project_points(points, fields, w, h, sx, sy, angle):
    co, si = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    return [(x*sx*w*co-y*sy*h*si, x*sx*w*si+y*sy*h*co, fields[k],weight)
            for x,y,k,weight in points]


def _score(mapped, cx, cy, w, h):
    total = mass = 0.
    for dx,dy,field,weight in mapped:
        x,y = dx+cx,dy+cy
        if 0<=x<w and 0<=y<h:
            total += field[int(y)*w+int(x)]*weight
            mass += weight
    return total/math.sqrt(mass) if mass>=.45 else -1.


def _separate(candidates, limit):
    kept = []
    for item in sorted(candidates,reverse=True):
        _, (sx,sy,x,y,a) = item
        if all(max(abs(x-u),abs(y-v),.3*abs(sx-r),.3*abs(sy-s),abs(a-b)/180)>.055
               for _,(r,s,u,v,b) in kept):
            kept.append(item)
            if len(kept)>=limit:
                break
    return kept


def _search(features, image, old):
    w,h = image.size
    coarse,fine = _field(image)
    points = _points(features,28)
    candidates = []
    scales = (.42,.52,.65,.8,1.,1.24,1.54,1.92,2.38,2.96)
    # Search around the optical centre. sx and sy are fractions of the
    # oriented RGB image, just like alignment.project(), including portrait views.
    for angle in (-8.,0.,8.):
        for sx in scales:
            for sy in scales:
                if not .48 <= sx*w/(sy*h) <= 2.45:
                    continue
                mapped = _project_points(points,coarse,w,h,sx,sy,angle)
                top = []
                for ix in range(round(-.32*w),round(.32*w)+1,4):
                    for iy in range(round(-.32*h),round(.32*h)+1,4):
                        score = _score(mapped,w*.5+ix,h*.5+iy,w,h)
                        top.append((score,(sx,sy,ix/w,iy/h,angle)))
                candidates.extend(_separate(top,2))
    seeds = [p for _,p in _separate(candidates,14)]
    seeds.append((1.,1.,0.,0.,0.))
    if abs(old["angle"])<=12 and abs(old["offset_x"])<=40 and abs(old["offset_y"])<=40:
        seeds.append((old["scale_x"],old["scale_y"],old["offset_x"]/100,
                      old["offset_y"]/100,old["angle"]))
    points = _points(features,80)
    winners = []
    for p in seeds:
        for field,ds,dt,da in ((coarse,.12,3,4),(coarse,.07,2,2),(fine,.04,1.5,1.5),
                               (fine,.022,1,.75),(fine,.012,.5,.5)):
            def score(params):
                sx,sy,x,y,angle = params
                if not (.32<=sx<=3.6 and .32<=sy<=3.6 and abs(x)<=.4 and abs(y)<=.4
                        and abs(angle)<=12 and .45<=sx*w/(sy*h)<=2.65):
                    return -1.
                mapped = _project_points(points,field,w,h,sx,sy,angle)
                return _score(mapped,w*(.5+x),h*(.5+y),w,h)
            for axis,length in enumerate((w,h)):
                variations = [p]
                for move in (-1,0,1):
                    for stretch in (-1,0,1):
                        q = list(p)
                        q[axis] *= 1+stretch*ds
                        q[axis+2] += move*dt/length
                        variations.append(tuple(q))
                p = max(variations,key=score)
            p = max((p,(*p[:4],p[4]-da),(*p[:4],p[4]+da)),key=score)
        winners.append((score(p),p))
    ranked = _separate(winners,2)
    best, (sx,sy,x,y,angle) = ranked[0]
    mapped = _project_points(points,fine,w,h,sx,sy,angle)
    hits = [[],[]]
    for (px,py,k,_),(dx,dy,f,_) in zip(points,mapped):
        u,v = dx+w*(.5+x),dy+h*(.5+y)
        if 0<=u<w and 0<=v<h and f[int(v)*w+int(u)]>=55:
            hits[k].append((px,py)[k])
    if best<32 or any(len(t)<3 or max(t)-min(t)<.12 for t in hits):
        raise ValueError("两路共同轮廓不足，请检查旋转和镜像，让目标四周都留出背景后再试")
    ambiguous = len(ranked)>1 and ranked[1][0] >= best*.94
    params = validate(dict(old,scale_x=round(sx,5),scale_y=round(sy,5),angle=round(angle,3),
                           offset_x=round(100*x,3),offset_y=round(100*y,3)))
    return params, sum(map(len,hits)), len(points), ambiguous


def overlap(parameters, size):
    """Clip the projected ToF rectangle in RGB; return both normalized polygons."""
    w,h = size
    corners = project((0,0,1,0,1,1,0,1),size,parameters)
    poly = list(zip(corners[::2],corners[1::2]))
    for axis,limit,sign in ((0,0,1),(0,w,-1),(1,0,1),(1,h,-1)):
        if not poly:
            break
        clipped = []
        prev = poly[-1]
        for point in poly:
            d0 = (prev[axis]-limit)*sign
            d1 = (point[axis]-limit)*sign
            if (d0>=0)!=(d1>=0):
                t = d0/(d0-d1)
                clipped.append(tuple(a+t*(b-a) for a,b in zip(prev,point)))
            if d1>=0:
                clipped.append(point)
            prev = point
        poly = clipped
    rgb = [(x/w,y/h) for x,y in poly]
    tof = []
    a = math.radians(parameters["angle"])
    co,si = math.cos(a),math.sin(a)
    for x,y in rgb:
        u,v = (x-.5-parameters["offset_x"]/100)*w,(y-.5-parameters["offset_y"]/100)*h
        tof.append((.5+(co*u+si*v)/(w*parameters["scale_x"]),
                    .5+(-si*u+co*v)/(h*parameters["scale_y"])))
    return rgb,tof


def area(polygon):
    return abs(sum(x*v-y*u for (x,y),(u,v) in zip(polygon,polygon[1:]+polygon[:1])))*.5


@dataclass
class Proposal:
    rgb: object
    signal: object
    segments: list
    parameters: dict
    hits: int
    count: int
    ambiguous: bool
    distance: float


def estimate(pairs, context, old):
    """Use a short static burst of previously checked TRI1 frames."""
    from PIL import Image, ImageChops, ImageStat
    if len(pairs)!=5:
        raise ValueError("需要连续 5 帧已同步画面")
    frames = []
    pictures = []
    for frame,rgb in pairs:
        if (frame.get("kind")!="FRAME" or rgb.get("kind")!="FRAME" or frame["warning_flags"]
                or frame["meta"]["rgb"]!=rgb["monotonic_ns"] or frame["sensor_id"]!=context["sensor_id"]
                or [frame["rows"],frame["cols"]]!=[context["rows"],context["cols"]]
                or list(rgb["image"].size)!=context["rgb_size"]):
            raise ValueError("同步数据或分辨率不一致，请等待重新锁定")
        frames.append(frame)
        im = rgb["image"]
        if im.width>768:
            im = im.resize((768,432), Image.Resampling.BOX)
        pictures.append(rotate_image(im,int(context["rgb_rotation"].rstrip("°"))))
    ref = pictures[2]
    size = (144,81) if ref.width>ref.height else (81,144)
    grey = [im.convert("L").resize(size,Image.Resampling.BILINEAR) for im in pictures]
    if any(ImageStat.Stat(ImageChops.difference(im,grey[2])).mean[0]>7 for im in grey):
        raise ValueError("画面变化过大，请固定相机和目标约一秒后重新估算")
    levels,w,h,features = _stable_map(frames,context)
    params,hits,count,ambiguous = _search(features,grey[2],old)
    rgb_area,tof_area = overlap(params,ref.size)
    if min(area(rgb_area),area(tof_area))<.12:
        raise ValueError("估算重叠范围过小，请调整安装方向或更换目标")
    valid = sorted(v for v in levels if v is not None)
    lo,hi = valid[len(valid)//20], valid[-1-len(valid)//20]
    signal = Image.new("L",(w,h))
    signal.putdata([0 if v is None else min(255,max(30,round(30+225*(v-lo)/max(.01,hi-lo))))
                    for v in levels])
    depths = [d for f in frames for d,ok in zip(f["distance_mm"],usable(f,f["config"]["threshold"])) if ok]
    return Proposal(ref,signal,[e.segment for e in features[:160]],params,hits,count,
                    ambiguous,median(depths))
