#include "../sdk/TofMountStore.h"
#include "../sdk/examples/RgbdOverlay/Registration.h"
#include <QtCore/QTemporaryDir>
#include <cassert>
#include <cstdio>

namespace {
template<class F> void mustReject(F operation)
{
    try { operation(); }
    catch (const std::runtime_error &) { return; }
    assert(false && "invalid profile was accepted");
}

void testCapabilities()
{
    using namespace DeviceProfiles;
    const QList<int> all{24,25,30,31,32,33};
    const auto legacy = fromHello(all, {});
    assert(legacy.size == 36 && legacy.depth_modes == 63 && legacy.imu_count == 0);
    assert(legacy.platform == CXWL_PLATFORM_UNSPECIFIED && legacy.tof_mount_degrees == -1);
    assert(legacy.mount_source == CXWL_MOUNT_SOURCE_UNKNOWN);
    for (uint32_t mode = 1; mode <= 6; ++mode) {
        assert(modeMask({all.at(mode-1)}) == (1u << (mode-1)));
        assert(supports(legacy, mode, 0, false) && !supports(legacy, mode, 1, false));
        assert(!supports(legacy, mode, 0, true));
    }
    assert(!modeBit(0) && !modeBit(7) && !modeBit(UINT32_MAX));
    mustReject([] { fromHello({14,99}, {}); });
    const auto motion = fromHello({24,25}, {{"imu_protocol",1}});
    assert(motion.imu_count == 1 && motion.imu_modes == 3 && motion.tof_mount_degrees == -1);
    assert(fromHello(all, {{"imu_protocol",2}}).imu_count == 0);
    QJsonObject descriptor{{"schema",1},{"soc","RV1103"},{"rgb_count",1},{"tof_count",1},
                           {"imu_modes",QJsonArray{25,33,45}}};
    const auto parse = [&] {
        return fromHello({24,25,30,32}, {{"imu_protocol",1},{"device_profile",descriptor}});
    };
    assert(parse().imu_modes == 2);
    for (int angle : {0,90}) {
        descriptor["tof_mount_degrees"] = angle;
        const auto caps = parse();
        assert(caps.platform == CXWL_PLATFORM_RV1103 && caps.tof_count == 1 && caps.rgb_count == 1);
        assert(caps.depth_modes == 23 && caps.imu_modes == 2 && caps.tof_mount_degrees == angle);
        assert(caps.mount_source == CXWL_MOUNT_SOURCE_DEVICE && supports(caps,2,0,true));
        assert(!supports(caps,1,0,true) && !supports(caps,6,0,false));
        assert(snapshot(caps)["tof_mount_degrees"] == angle);
    }
    for (const auto &invalid : QList<QJsonObject>{{{"soc","RV1126"}},{{"soc","RV1103B"}},
          {{"tof_count",2}},{{"rgb_count",0}},{{"schema",2}},{{"tof_mount_degrees",180}},
          {{"tof_mount_degrees","0"}},{{"imu_modes",1}},{{"imu_modes",QJsonArray{"25"}}}}) {
        const auto good = descriptor;
        const auto it = invalid.begin();
        descriptor[it.key()] = it.value();
        mustReject(parse);
        descriptor = good;
    }
    mustReject([&] { fromHello(all, {{"device_profile",QJsonValue::Null}}); });
}

void writeFile(const QString &path, const QByteArray &data)
{
    QFile file(path);
    assert(file.open(QIODevice::WriteOnly) && file.write(data) == data.size());
}

void testStore(const QString &path)
{
    using namespace TofMountStore;
    const auto a = binding("camera-a", "instance");
    const auto b = binding("camera-b", "instance");
    const auto c = binding("camera-a", "replacement");
    assert(a != b && a != c && b != c);
    mustReject([] { binding("", "missing"); });
    mustReject([] { binding("missing", ""); });
    auto caps = DeviceProfiles::fromHello({24}, {});
    resolve(caps,path,a);
    assert(caps.tof_mount_degrees == -1 && !QFile::exists(path));
    assert(save(path,a,0) && save(path,b,90) && !save(path,b,180));
    resolve(caps,path,a);
    assert(caps.tof_mount_degrees == 0 && caps.mount_source == CXWL_MOUNT_SOURCE_LOCAL);
    resolve(caps,path,b);
    assert(caps.tof_mount_degrees == 90 && caps.mount_source == CXWL_MOUNT_SOURCE_LOCAL);
    resolve(caps,path,c);
    assert(caps.tof_mount_degrees == -1);
    assert(QFile::copy(TofMountStore::path(path,a),TofMountStore::path(path,c)));
    resolve(caps,path,c);
    assert(caps.tof_mount_degrees == -1);
    caps.mount_source = CXWL_MOUNT_SOURCE_DEVICE;
    caps.tof_mount_degrees = 90;
    resolve(caps,path,a);
    assert(caps.tof_mount_degrees == 90 && caps.mount_source == CXWL_MOUNT_SOURCE_DEVICE);
    caps.mount_source = CXWL_MOUNT_SOURCE_UNKNOWN;
    assert(save(path,a,-1));
    resolve(caps,path,a);
    assert(caps.tof_mount_degrees == -1 && caps.mount_source == CXWL_MOUNT_SOURCE_UNKNOWN);
    for (const auto &bytes : {QByteArray("{"), QByteArray(5000, 'x')}) {
        writeFile(TofMountStore::path(path,b),bytes);
        resolve(caps,path,b);
        assert(caps.tof_mount_degrees == -1);
    }
    assert(!QFile::exists(path));
}

void testRegistration(QString reference, const QString &temporary)
{
    QImage native(3,2,QImage::Format_RGB32);
    for (int i=0;i<6;++i) native.setPixel(i%3,i/3,qRgb(i,0,0));
    const auto zero = orientTofPreview(native,0,true);
    const auto ninety = orientTofPreview(native,90,true);
    assert(orientTofPreview(native,-1,true) == native && orientTofPreview(native,0,false) == native);
    assert(zero.size() == QSize(3,2) && ninety.size() == QSize(2,3));
    for (int y=0;y<2;++y) for (int x=0;x<3;++x) {
        assert(zero.pixel(2-x,y) == native.pixel(x,y));
        assert(ninety.pixel(y,x) == native.pixel(x,y));
    }
    const auto calibrated = loadCalibration(reference);
    assert(compatibleMount(calibrated,90) && !compatibleMount(calibrated,0) && !compatibleMount(calibrated,-1));
    QFile file(reference);
    assert(file.open(QIODevice::ReadOnly));
    auto model = QJsonDocument::fromJson(file.readAll()).object();
    model.remove("tof_mount_degrees");
    writeFile(temporary,QJsonDocument(model).toJson());
    assert(!compatibleMount(loadCalibration(temporary),90));
    model["tof_mount_degrees"] = 0;
    writeFile(temporary,QJsonDocument(model).toJson());
    mustReject([&] { loadCalibration(temporary); });
    // Synthetic axis-aligned matrix used only for the algorithm test.
    model["R"] = QJsonArray{QJsonArray{1,0,0}, QJsonArray{0,1,0}, QJsonArray{0,0,1}};
    writeFile(temporary,QJsonDocument(model).toJson());
    const auto aligned = loadCalibration(temporary);
    assert(compatibleMount(aligned,0) && !compatibleMount(aligned,90) && !compatibleMount(aligned,-1));
}
}

int main(int argc,char **argv)
{
    assert(argc == 2);
    QTemporaryDir folder;
    assert(folder.isValid());
    testCapabilities();
    testStore(folder.filePath("devices.json"));
    testRegistration(QString::fromLocal8Bit(argv[1]),folder.filePath("synthetic.json"));
    std::puts("PASS device profiles, per-camera mount settings, native grid and registration guard");
}
