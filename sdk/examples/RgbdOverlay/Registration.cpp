#include "Registration.h"
#include <QTransform>
#include <cmath>

std::optional<QPointF> projectToRgb(const CxwlDepthPoint &point, const Calibration &c)
{
    if (!(point.z_m > 0)) return {};

    // 原生 ToF XYZ 和平移均以米计。变换到 RGB 的右手光学坐标。
    auto component = [&](int axis) {
        const auto &r = c.R[axis];
        return r[0] * point.x_m + r[1] * point.y_m + r[2] * point.z_m + c.tMeters[axis];
    };
    const double z = component(2);
    if (!(z > 0) || !std::isfinite(z)) return {};
    const double x = component(0) / z, y = component(1) / z;

    // OpenCV 五参数畸变模型，然后应用同一光学坐标系下的内参。
    const auto [k1, k2, p1, p2, k3] = c.distortion;
    const double r2 = x*x + y*y;
    const double radial = 1 + r2 * (k1 + r2 * (k2 + r2*k3));
    const double xd = x*radial + 2*p1*x*y + p2*(r2 + 2*x*x);
    const double yd = y*radial + p1*(r2 + 2*y*y) + 2*p2*x*y;
    const double uOpt = c.K[0][0] * xd + c.K[0][2];
    const double vOpt = c.K[1][1] * yd + c.K[1][2];

    // H 将光学像素映射到 SDK RGB8 的原始行列，只应用一次。
    const auto &h = c.modelToSdk;
    const double u = h[0][0]*uOpt + h[0][1]*vOpt + h[0][2];
    const double v = h[1][0]*uOpt + h[1][1]*vOpt + h[1][2];
    if (u >= 0 && u < 2304 && v >= 0 && v < 1296) return QPointF(u, v);
    return {};
}

bool compatibleMount(const Calibration &c, int degrees)
{
    if (c.tofMountDegrees != degrees) return false;
    if (degrees == CXWL_TOF_MOUNT_0) return c.R[0][0] > std::abs(c.R[1][0]);
    if (degrees == CXWL_TOF_MOUNT_90) return c.R[1][0] > std::abs(c.R[0][0]);
    return false;
}

QImage orientTofPreview(const QImage &nativeGrid, int degrees, bool mirror)
{
    if (degrees != CXWL_TOF_MOUNT_0 && degrees != CXWL_TOF_MOUNT_90) return nativeGrid;
    auto preview = degrees == CXWL_TOF_MOUNT_90
        ? nativeGrid.transformed(QTransform().rotate(90)) : nativeGrid;
    return mirror ? preview.flipped(Qt::Horizontal) : preview;
}
