#pragma once
#include "CameraTransport.h"
#include <QtCore/QCryptographicHash>
#include <QtCore/QFile>
#include <QtCore/QRegularExpression>
#include <QtCore/QUuid>
#include <QtNetwork/QSslConfiguration>
#include <QtNetwork/QSslSocket>

namespace DeviceService::Product {
// A new public model must have its own approved pair. A CX101 certificate
// cannot be relabelled as another product by changing its part number.
inline bool validProduct(const QString &model, const QString &part)
{
    if (model == "EMRGBD-105") return part == "EMRGBD-105-STD";
    static const QRegularExpression syntax(QStringLiteral("\\A[A-Z0-9][A-Z0-9._/-]{0,47}\\z"));
    return model == "CX101" && !part.startsWith("EMRGBD-") && syntax.match(part).hasMatch();
}

inline QString normalize(const QString &value)
{
    static const QRegularExpression syntax(QStringLiteral(
        "\\A(?:[A-HJ-NP-Z2-9]{12}|[A-HJ-NP-Z2-9]{4}(?:-[A-HJ-NP-Z2-9]{4}){2})\\z"));
    if (!syntax.match(value).hasMatch()) return {};
    auto raw = value;
    return raw.remove(QLatin1Char('-'));
}

inline QSslCertificate deviceRoot()
{
#if defined(CX101_TRANSPORT_TEST) && defined(CX101_DEVICE_ROOT_HEADER)
#error "CX101 loopback test binaries may not include a production root"
#elif defined(CX101_TRANSPORT_TEST)
    // Only present in a separately compiled loopback test binary.
    QFile root(qEnvironmentVariable("CX101_TEST_CA"));
    Transport::require(root.open(QIODevice::ReadOnly), QStringLiteral("Missing loopback test CA"));
    const auto pem = root.read(8192);
#elif defined(CX101_DEVICE_ROOT_HEADER)
    // Release builds import the approved public CA as a compile-time string literal.
    const QByteArray pem =
#include CX101_DEVICE_ROOT_HEADER
    ;
#else
    // Never accept an arbitrary OS root or a user-provided path for product identity.
    const QByteArray pem;
#endif
    const auto roots = QSslCertificate::fromData(pem);
    Transport::require(roots.size() == 1 && !roots.first().isNull(), QStringLiteral("此构建未配置 CX101 设备信任根"));
    return roots.first();
}

inline QJsonObject handshake(QSslSocket &socket, const Endpoint &e, QDeadlineTimer &deadline)
{
    using Transport::require;
    const auto ca = deviceRoot();
    auto config = socket.sslConfiguration();
    config.setCaCertificates({ca});
    config.setProtocol(QSsl::TlsV1_3);
    config.setPeerVerifyMode(QSslSocket::VerifyPeer);
    config.setSslOption(QSsl::SslOptionDisableSessionSharing, true);
    config.setSslOption(QSsl::SslOptionDisableSessionPersistence, true);
    socket.setSslConfiguration(config);
    const QString host = QStringLiteral("usb-") + e.serial + QStringLiteral(".cx101.invalid");
    socket.setPeerVerifyName(host);
    socket.startClientEncryption();
    const bool encrypted=!deadline.hasExpired() && socket.waitForEncrypted(int(deadline.remainingTime()))
            && socket.isEncrypted() && socket.sessionProtocol() == QSsl::TlsV1_3;
#ifdef CX101_TRANSPORT_TEST
    require(encrypted, QSslSocket::activeBackend()+" "+socket.errorString()
            +" protocol "+QString::number(int(socket.sessionProtocol())));
#else
    require(encrypted,QStringLiteral("相机证书或 TLS 1.3 验证失败"));
#endif
    const auto leaf = socket.peerCertificate();
    const auto pin = leaf.digest(QCryptographicHash::Sha256).toHex();
    require(!leaf.isNull() && pin.size() == 64 && (e.leaf.isEmpty() || pin == e.leaf)
            && leaf.subjectAlternativeNames().values(QSsl::DnsEntry) == QStringList{host},
            QStringLiteral("相机证书或 USB 已改变"));
    auto one = [&](const QByteArray &field) {
        // Schannel returns the UID attribute's dotted OID. OpenSSL calls the same attribute UID.
        const QByteArray oid("0.9.2342.19200300.100.1.1");
        const auto names=leaf.subjectInfoAttributes();
        auto key=field;
        if(field=="UID" && names.contains(oid)) {
            require(!names.contains("UID"),QStringLiteral("证书中的设备密钥标识重复"));
            key=oid;
        }
        const auto values = leaf.subjectInfo(key);
        require(values.size() == 1, QStringLiteral("证书缺少唯一的设备标识"));
        return values.first();
    };
    auto sn = one("CN"), model = one("O"), part = one("OU"), revision = one("serialNumber"), keyId = one("UID");
    require(!sn.isEmpty() && sn == normalize(sn) && validProduct(model, part)
            && QRegularExpression("\\A[1-9][0-9]{0,8}\\z").match(revision).hasMatch()
            && QRegularExpression("\\A[a-f0-9]{64}\\z").match(keyId).hasMatch(),
            QStringLiteral("整机声明不完整"));
    return {{"certificate_sha256", QString::fromLatin1(pin)}, {"public_sn",sn}, {"model",model},
            {"part_no",part}, {"revision",revision}, {"key_id",keyId}};
}

inline void confirm(const QJsonObject &bound, const QJsonObject &body)
{
    using Transport::require;
#if defined(CXWL_DEPTH_TRIAL_ONLY)
#if !defined(CX101_DEVICE_ROOT_HEADER) || defined(CX101_TRANSPORT_TEST)
#error "A trial library requires its own fixed, offline device trust root"
#endif
    const bool productRole = body["firmware"] == "TRIAL" && bound["public_sn"].toString().startsWith("TEST");
#else
    const bool productRole = body["firmware"] == "PRODUCTION";
#endif
    require(productRole && body["maintenance"].isBool()
            && body["dual_green"].isBool(), QStringLiteral("客户机能力无效"));
    for (auto key : {"public_sn","model","part_no","revision","key_id"})
        require(body[key] == bound[key], QStringLiteral("设备声明与签发证书不一致"));
    for (auto key : {"config_sha256","rgb_sha256"})
        require(QRegularExpression("\\A[a-f0-9]{64}\\z").match(body[key].toString()).hasMatch(),
                QStringLiteral("缺少参数摘要"));
}

inline QByteArray sessionKey(const Identity &identity)
{
    if (identity.endpoint.leaf.isEmpty()) return Transport::credential(identity, false);
    // A single volatile capture/operation token, shared only inside this TLS-protected session.
    return (QUuid::createUuid().toString(QUuid::Id128)+QUuid::createUuid().toString(QUuid::Id128)).toLatin1();
}
} // namespace DeviceService::Product
