"""Per-zone host offset calibration and independent accuracy statistics."""
import datetime
import json
import math
import statistics

from protocol import MODES, config_signature, usable


def reference_map(rows, cols, distance, geometry="center", expected=None):
    if not math.isfinite(distance) or distance <= 0:
        raise ValueError("真实距离必须是正数")
    if geometry == "map":
        if expected is None or len(expected) != rows * cols:
            raise ValueError("参考距离矩阵尺寸不匹配")
        if any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in expected):
            raise ValueError("参考距离矩阵必须为有限正数，单位 mm")
        return list(expected)
    if geometry != "center":
        raise ValueError("全区域校正必须导入逐区域参考距离矩阵")
    # Without verified angular geometry, a uniform plane is only used near the axis.
    return [distance if abs(r - (rows - 1) / 2) < 1 and abs(c - (cols - 1) / 2) < 1 else None
            for r in range(rows) for c in range(cols)]


class Capture:
    def __init__(self, config, sensor_id, count, distance, geometry="center", expected=None,
                 min_valid_fraction=0.9, max_std_mm=10.0):
        if type(count) is not int or not 10 <= count <= 5000:
            raise ValueError("采样帧数范围为 10..5000")
        self.config = dict(config)
        self.sensor_id = sensor_id
        _, _, self.rows, self.cols = MODES[config["resolution"]]
        self.references = reference_map(self.rows, self.cols, distance, geometry, expected)
        self.geometry, self.distance, self.target_count = geometry, distance, count
        self.min_valid_fraction, self.max_std_mm = min_valid_fraction, max_std_mm
        self.values = [[] for _ in self.references]
        self.count = 0
        self.last_key = None
        self.rejected = 0
        self.fov = None

    def add(self, frame):
        if config_signature(frame["config"]) != config_signature(self.config):
            raise ValueError("采集过程中配置发生变化，请重新采样")
        if frame.get("sensor_id") != self.sensor_id:
            raise ValueError("模块标识发生变化")
        if (frame["rows"], frame["cols"]) != (self.rows, self.cols):
            raise ValueError("实际帧分辨率与测试配置不一致")
        if len(frame["distance_mm"]) != len(self.values):
            raise ValueError("距离矩阵长度错误")
        key = frame["monotonic_ns"]
        if self.last_key is not None and key <= self.last_key:
            return False
        if self.fov is not None and frame["fov_correction"] != self.fov:
            raise ValueError("FOV correction 发生变化")
        self.fov = frame["fov_correction"]
        self.last_key = key
        good = usable(frame, self.config["threshold"])
        self.count += 1
        if not any(good):
            self.rejected += 1
        for i, valid in enumerate(good):
            if valid:
                self.values[i].append(frame["distance_mm"][i])
        return True

    def report(self, calibration=None):
        zones = []
        for i, values in enumerate(self.values):
            mean = statistics.mean(values) if values else None
            std = statistics.pstdev(values) if values else None
            ref = self.references[i]
            offset = calibration["offset_mm"][i] if calibration else None
            zones.append(dict(row=i // self.cols, col=i % self.cols, samples=len(values),
                              valid_fraction=len(values) / max(self.count, 1), mean_mm=mean,
                              std_mm=std, reference_mm=ref,
                              bias_mm=mean - ref if mean is not None and ref is not None else None,
                              corrected_bias_mm=mean - offset - ref
                              if mean is not None and ref is not None and offset is not None else None))
        roi = [z for z in zones if z["reference_mm"] is not None]
        errors = [z["bias_mm"] for z in roi if z["bias_mm"] is not None]
        corrected = [z["corrected_bias_mm"] for z in roi if z["corrected_bias_mm"] is not None]
        return dict(schema=1, created_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    config=self.config, sensor_id=self.sensor_id, frames=self.count,
                    rejected_frames=self.rejected, rows=self.rows, cols=self.cols,
                    geometry=self.geometry, distance_mm=self.distance, fov_correction=self.fov,
                    roi_valid_fraction=sum(z["valid_fraction"] for z in roi) / max(len(roi), 1),
                    roi_mean_bias_mm=statistics.mean(errors) if errors else None,
                    roi_rmse_mm=math.sqrt(statistics.mean([v*v for v in errors])) if errors else None,
                    corrected_roi_rmse_mm=math.sqrt(statistics.mean([v*v for v in corrected])) if corrected else None,
                    zones=zones)

    def build_calibration(self):
        if self.count < self.target_count:
            raise ValueError("采样尚未完成")
        if not self.sensor_id or self.sensor_id in ("0", "unknown"):
            raise ValueError("模块序列号未知，不能生成可复用校正表")
        offsets = []
        report = self.report()
        for z in report["zones"]:
            accepted = (z["bias_mm"] is not None and z["valid_fraction"] >= self.min_valid_fraction
                        and z["std_mm"] <= self.max_std_mm)
            offsets.append(z["bias_mm"] if accepted else None)
        if all(v is None for v in offsets):
            raise ValueError("没有区域满足有效率及抖动门限，未生成校正表")
        return dict(schema=1, sensor_id=self.sensor_id, config=self.config, rows=self.rows, cols=self.cols,
                    fov_correction=self.fov, geometry=self.geometry, distance_mm=self.distance,
                    min_valid_fraction=self.min_valid_fraction, max_std_mm=self.max_std_mm,
                    created_at=report["created_at"], offset_mm=offsets,
                    sample_report=report)


def validate_calibration(table, frame):
    if table.get("schema") != 1 or table.get("sensor_id") != frame.get("sensor_id"):
        raise ValueError("校正表版本或模块标识不匹配")
    if config_signature(table["config"]) != config_signature(frame["config"]):
        raise ValueError("校正表的分辨率/精度/总线/参数与当前配置不匹配")
    if (table["rows"], table["cols"], table["fov_correction"]) != (
            frame["rows"], frame["cols"], frame["fov_correction"]):
        raise ValueError("校正表尺寸或 FOV correction 不匹配")
    offsets = table["offset_mm"]
    if len(offsets) != frame["rows"] * frame["cols"] or any(
            x is not None and (type(x) not in (float, int) or not math.isfinite(x)) for x in offsets):
        raise ValueError("校正表偏移数组无效")


def corrected_distances(table, frame):
    validate_calibration(table, frame)
    return [d - o if o is not None else d for d, o in zip(frame["distance_mm"], table["offset_mm"])]
