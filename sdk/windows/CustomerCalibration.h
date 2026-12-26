#pragma once
#include "ProductIdentity.h"
#include <QtCore/QScopeGuard>
#include <cmath>

namespace DeviceService::Product {
// Only operation and previously verified configuration hash cross the wire. No file upload.
inline QJsonObject dualGreen(const Identity &i, const QByteArray &operation)
{
    using namespace Transport;
    require(!i.endpoint.leaf.isEmpty() && i.product["dual_green"].toBool(),QStringLiteral("设备不支持受控双绿校正"));
    const auto secret=sessionKey(i);
    if(operation=="LSC") return request(i,secret,"LSC");
    require(!i.active && (operation=="MEASURE" || operation=="FACTORY"),QStringLiteral("请先停采并指定有效的校正操作"));
    const auto preview=request(i,secret,"RGBPREVIEW",{operation,i.product["config_sha256"].toString().toLatin1()},310000);
    const auto token=preview["token"].toString().toLatin1();
    require(QRegularExpression("\\A[0-9a-f]{16}\\z").match(QString::fromLatin1(token)).hasMatch(),
            QStringLiteral("校正会话回执无效"));
    bool commitSent=false;
    const auto cleanup=qScopeGuard([&] {
        if (!commitSent) try {request(i,secret,"RGBCANCEL",{token});} catch (const std::exception &) {}
    });
    const auto fit=preview["fit"].toObject();
    const auto iq=fit["sha256"].toString().toLatin1(), record=fit["record"].toString().toLatin1();
    const QRegularExpression hash("\\A[0-9a-f]{64}\\z");
    require(preview["trial_loaded"]==true && hash.match(QString::fromLatin1(iq)).hasMatch() &&
            hash.match(QString::fromLatin1(record)).hasMatch(),QStringLiteral("校正试载或校验失败"));
    if(operation=="MEASURE") {
        const double before=fit["before"].toDouble(-1.), after=fit["after"].toDouble(-1.);
        require(fit["frames"]==21 && fit["training"].toInt()>=2916 && fit["validation"].toInt()>=2916 &&
                std::isfinite(before) && std::isfinite(after) && after>=0 && after<=before && before<.5,
                QStringLiteral("白场样本不足或校正误差未通过，请检查照明"));
    } else {
        require(fit["frames"]==0,QStringLiteral("出厂校正回执无效"));
    }
    commitSent=true;
    const auto response=request(i,secret,"RGBCOMMIT",{token,iq,record},60000);
    const auto fresh=inspectEndpoint(i.endpoint);
    const auto source=operation=="MEASURE"?QStringLiteral("CUSTOMER"):QStringLiteral("FACTORY");
    require(response["verified"]==true && fresh.boot==i.boot && fresh.instance==i.instance &&
            response["record"].toString().toLatin1()==record &&
            response["rgb_sha256"].toString().toLatin1()==iq && response["key_id"]==i.product["key_id"] &&
            response["public_sn"]==i.product["public_sn"] && fresh.product["public_sn"]==i.product["public_sn"] &&
            fresh.product["source"]==source && fresh.product["rgb_sha256"]==response["rgb_sha256"] &&
            fresh.product["config_sha256"]==response["config_sha256"],
            QStringLiteral("校正结果未能读回，请先重新扫描并核实当前状态"));
    return {{"rgb_lsc",QJsonObject{{"state","deployed"},{"result","installed"},{"verified",true},
                {"trial_loaded",true},{"public_sn",fresh.product["public_sn"]},{"source",source},
                {"iq_sha256",QString::fromLatin1(iq)},{"config_sha256",fresh.product["config_sha256"]},
                {"fit",fit}}}};
}
} // namespace DeviceService::Product
