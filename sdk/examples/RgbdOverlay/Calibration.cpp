#include "Registration.h"
#include <QFile>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <cmath>
#include <stdexcept>

namespace {
template<std::size_t N>
std::array<double, N> numbers(const QJsonValue &value)
{
    const auto array = value.toArray();
    if (array.size() != int(N)) throw std::runtime_error("Invalid calibration dimensions");
    std::array<double, N> result{};
    for (std::size_t i = 0; i < N; ++i) {
        const auto number = array.at(int(i));
        if (!number.isDouble() || !std::isfinite(number.toDouble()))
            throw std::runtime_error("Invalid calibration number");
        result[i] = number.toDouble();
    }
    return result;
}

Matrix3 matrix(const QJsonValue &value)
{
    const auto rows = value.toArray();
    if (rows.size() != 3) throw std::runtime_error("Expected three matrix rows");
    return {numbers<3>(rows[0]), numbers<3>(rows[1]), numbers<3>(rows[2])};
}
}

Calibration loadCalibration(const QString &path)
{
    QFile file(path);
    if (!file.open(QIODevice::ReadOnly)) throw std::runtime_error("Cannot open calibration JSON");
    const auto root = QJsonDocument::fromJson(file.readAll()).object();
    const auto model = root["rgb_optical_model"].toObject();
    if (root["source_frame"] != "native SDK ToF XYZ, metres" ||
        root["target_frame"] != "right-handed RGB optical" ||
        model["image_size"].toArray() != QJsonArray{2304, 1296} ||
        root["tof_grid"].toArray() != QJsonArray{48, 32})
        throw std::runtime_error("Expected native 48x32 ToF to 2304x1296 RGB optical calibration");
    Calibration c{matrix(root["R"]), matrix(model["K"]), matrix(model["model_pixels_to_sdk_pixels"]),
                  numbers<3>(root["t_m"]), numbers<5>(model["D"])};
    const std::array<double, 3> affineRow{0, 0, 1};
    if (c.modelToSdk[2] != affineRow || c.K[2] != affineRow || c.K[0][1] != 0 || c.K[1][0] != 0 ||
        c.K[0][0] <= 0 || c.K[1][1] <= 0)
        throw std::runtime_error("Unsupported RGB optical model");
    if (root.contains("tof_mount_degrees")) {
        c.tofMountDegrees = root.value("tof_mount_degrees").toInt(-1);
        // The first column describes native ToF +X in the RGB optical frame.
        // A relabelled 90° matrix must never masquerade as a 0° calibration.
        if (!compatibleMount(c, c.tofMountDegrees))
            throw std::runtime_error("Invalid tof_mount_degrees or inconsistent ToF-to-RGB rotation");
    }
    return c;
}
