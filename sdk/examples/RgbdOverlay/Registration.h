#pragma once

#include <DepthSdk.h>
#include <QImage>
#include <QPointF>
#include <QString>
#include <array>
#include <optional>

using Matrix3 = std::array<std::array<double, 3>, 3>;

struct Calibration {
    Matrix3 R, K, modelToSdk;
    std::array<double, 3> tMeters;
    std::array<double, 5> distortion;
};

Calibration loadCalibration(const QString &path);
std::optional<QPointF> projectToRgb(const CxwlDepthPoint &point, const Calibration &calibration);
QImage orientTofPreview(const QImage &nativeGrid);
