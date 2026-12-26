#pragma once
#include "DeviceProfiles.h"
#include <QtCore/QCryptographicHash>
#include <QtCore/QDir>
#include <QtCore/QFile>
#include <QtCore/QJsonDocument>
#include <QtCore/QSaveFile>

// A small sidecar per physical identity. Never edit or extend the CX2 registry,
// and never import a local setting into an authenticated product declaration.
namespace TofMountStore {
inline QString binding(const QString &serial, const QString &identity)
{
    if (serial.isEmpty() || identity.isEmpty()) throw std::runtime_error("Missing camera identity");
    return QString::fromLatin1(QCryptographicHash::hash(
        serial.toUtf8() + '\0' + identity.toUtf8(), QCryptographicHash::Sha256).toHex());
}

inline QString path(const QString &store, const QString &key)
{
    return store + ".mounts/" + key + ".json";
}

inline void resolve(CxwlDepthDeviceCapabilities &caps, const QString &store, const QString &key)
{
    if (caps.mount_source == CXWL_MOUNT_SOURCE_DEVICE) return;
    caps.mount_source = CXWL_MOUNT_SOURCE_UNKNOWN;
    caps.tof_mount_degrees = CXWL_TOF_MOUNT_UNKNOWN;
    QFile file(path(store, key));
    if (!file.open(QIODevice::ReadOnly)) return;
    const auto data = file.read(4097);
    if (data.size() > 4096 || file.error() != QFileDevice::NoError) return;
    const auto obj = QJsonDocument::fromJson(data).object();
    const int degrees = obj.value("tof_mount_degrees").toInt(-1);
    if (obj.value("schema") != 1 || obj.value("binding") != key || !DeviceProfiles::knownMount(degrees)) return;
    caps.tof_mount_degrees = degrees;
    caps.mount_source = CXWL_MOUNT_SOURCE_LOCAL;
}

inline bool save(const QString &store, const QString &key, int degrees)
{
    if (!DeviceProfiles::knownMount(degrees) && degrees != CXWL_TOF_MOUNT_UNKNOWN) return false;
    if (!QDir().mkpath(store + ".mounts")) return false;
    const QJsonObject obj{{"schema", 1}, {"binding", key}, {"tof_mount_degrees", degrees}};
    const auto data = QJsonDocument(obj).toJson(QJsonDocument::Compact);
    QSaveFile file(path(store, key));
    return file.open(QIODevice::WriteOnly) && file.write(data) == data.size() && file.commit();
}
} // namespace TofMountStore
