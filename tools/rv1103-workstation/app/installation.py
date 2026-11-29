"""Validated installation profiles, independent of temporal pairing."""
from alignment import validate

CURRENT = dict(tof_rotation="180°", rgb_rotation="90°", tof_mirror=True)

def validate_profile(data, current):
    if data["schema"] not in (1, 2):
        raise ValueError("不支持的安装配置版本")
    context = data["context"]
    for key in ("sensor_id", "rows", "cols", "rgb_size"):
        if context[key] != current[key]:
            raise ValueError("安装配置与当前模块或分辨率不匹配")
    for key in ("tof_rotation", "rgb_rotation"):
        if context[key] not in ("0°", "90°", "180°", "270°"):
            raise ValueError("安装角度必须为 0/90/180/270°")
    if type(context["tof_mirror"]) is not bool:
        raise ValueError("镜像设置必须为布尔值")
    if data["schema"] == 1 and context != current:
        raise ValueError("旧版对齐参数必须与当前显示方向一致")
    name = data.get("name", "导入安装配置")
    if not isinstance(name, str) or not name.strip() or len(name) > 80:
        raise ValueError("安装配置名称须为 1..80 字符")
    return dict(context), validate(data["parameters"]), name
