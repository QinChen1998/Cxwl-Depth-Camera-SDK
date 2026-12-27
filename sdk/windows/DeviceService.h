#pragma once
#include "../DepthSdk.h"
#include "../../sensors/RvDeviceStore.h"
#include <QtCore/QJsonObject>
#include <QtCore/QThread>
#include <QtCore/QSemaphore>
#include <QtNetwork/QHostAddress>
#include <memory>
#include <stdexcept>

namespace DeviceService {
// Carry the failure category across the capture worker without parsing translated text.
struct RegistrationError : std::runtime_error {
    using std::runtime_error::runtime_error;
};
struct ReleaseError : std::runtime_error {
    using std::runtime_error::runtime_error;
};

struct Endpoint {
    QString serial, adapter;
    QHostAddress local, remote;
    quint32 index=0;
    QByteArray leaf{}; // Per-connection CX3 certificate fingerprint. Never persisted.
};
struct Identity {
    Endpoint endpoint;
    QString instance, boot, epoch;
    bool active=false;
    QList<int> modes;
    QJsonObject product{};
    CxwlDepthDeviceCapabilities capabilities{};
    bool synchronized=false, syncRgb30=false;
    bool supportsSync(int rgbHz) const {
        return synchronized && (rgbHz==15 || (rgbHz==30 && syncRgb30));
    }
};
struct Capture {
    Identity identity;
    QByteArray credential, grant;
    QString generation;
    QJsonObject receipt;
};
QList<Endpoint> attached();
Identity inspect(const QString &serial={});
Identity inspectEndpoint(const Endpoint &endpoint);
QString inspectFirmwareBuild(const Identity &identity);
RvDeviceProfile profile(const Identity &,const QVector<RvDeviceProfile> &);
void enroll(const Identity &);
QString hostAuthorizationId(const Identity &);
Capture start(const RvDeviceProfile &,int mode,const QString &generation,const QString &expectedBoot,
              bool imu,const QString &store,int syncRgbHz=0);
void stop(const Capture &);
void heartbeat(const Capture &);
QJsonObject manage(const RvDeviceProfile &,const QByteArray &operation);

class MediaPipe;
QJsonObject tune(const RvDeviceProfile &,const QString &,const QJsonObject &,std::shared_ptr<MediaPipe> &);

class MediaPipe final:public QThread {
public:
    MediaPipe(const Capture &,bool color);
    MediaPipe(const Capture &,QByteArray stream);
    ~MediaPipe() override;
    quint16 listenPort();
protected:
    void run() override;
private:
    Capture capture;
    QByteArray stream;
    QSemaphore ready;
    quint16 port=0;
};
}
