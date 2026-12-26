#include "Capture.h"
#include <QCommandLineParser>
#include <QCoreApplication>
#include <QSaveFile>
#include <QTimer>
#include <cmath>
#include <cstdio>
#include <memory>
#ifdef _WIN32
#include <QApplication>
int showPreview(QApplication &app, Capture &capture);
#endif

namespace {
int savePair(QCoreApplication &app, Capture &capture, const QString &path)
{
    QElapsedTimer timeout;
    QElapsedTimer videoWarmup;
    timeout.start();
    QTimer poll;
    QObject::connect(&poll, &QTimer::timeout, &app, [&] {
        const auto error = capture.error();
        if (!error.isEmpty() || timeout.elapsed() > 30000) {
            std::fprintf(stderr, "%s\n", error.isEmpty() ? "Timed out waiting for registered RGB and ToF data"
                                                       : qPrintable(error));
            app.exit(1);
            return;
        }
        const auto pair = capture.latestPair();
        if (pair && !pair->canProject) {
            std::fprintf(stderr, "%s\n", pair->mountDegrees == CXWL_TOF_MOUNT_UNKNOWN
                ? "Unknown ToF mount. Set this camera's angle using DeviceManagement profile or profile-sn."
                : "A matching ToF-to-RGB calibration with tof_mount_degrees is required. Use --calibration.");
            app.exit(1);
            return;
        }
        if (!pair || pair->pixels.isEmpty()) return;
        // H.265 can initially return a gray picture while waiting for its reference frames.
        if (!videoWarmup.isValid()) videoWarmup.start();
        if (videoWarmup.elapsed() < 3000) return;
        QSaveFile file(path);
        if (!file.open(QIODevice::WriteOnly) || !overlayImage(*pair).save(&file, "PNG") || !file.commit()) {
            std::fprintf(stderr, "Cannot write overlay PNG: %s\n", qPrintable(path));
            app.exit(1);
            return;
        }
        std::printf("RGB %llu, ToF %llu, %lld projected points\n",
                    pair->rgbSequence, pair->tofSequence, static_cast<long long>(pair->pixels.size()));
        app.exit(0);
    });
    capture.start();
    poll.start(30);
    return app.exec();
}

int projectPoint(const QString &argument, const Calibration &calibration)
{
    const auto values = argument.split(',');
    CxwlDepthPoint point{};
    float *fields[] = {&point.x_m, &point.y_m, &point.z_m};
    if (values.size() != 3) throw std::invalid_argument("Use --project X,Y,Z (metres)");
    for (int i = 0; i < 3; ++i) {
        bool ok = false;
        *fields[i] = values[i].toFloat(&ok);
        if (!ok || !std::isfinite(*fields[i])) throw std::invalid_argument("Expected finite XYZ in metres");
    }
    const auto pixel = projectToRgb(point, calibration);
    if (!pixel) throw std::runtime_error("Point outside the RGB image or behind the sensor");
    std::printf("%.6f %.6f\n", pixel->x(), pixel->y());
    return 0;
}
}

int main(int argc, char **argv)
{
    std::unique_ptr<QCoreApplication> app;
#ifdef _WIN32
    // Command-line modes also work on a host without a display.
    bool window = true;
    for (int i = 1; i < argc; ++i) {
        const QByteArray arg(argv[i]);
        if (arg == "--save" || arg.startsWith("--save=") || arg == "--project" ||
            arg.startsWith("--project=") || arg == "--help" || arg == "-h") window = false;
    }
    if (window) app = std::make_unique<QApplication>(argc, argv);
#endif
    if (!app) app = std::make_unique<QCoreApplication>(argc, argv);
    QCommandLineParser parser;
    parser.setApplicationDescription("CXWL RGB / ToF registration, normal 48x32 mode");
    parser.addHelpOption();
    parser.addOption({"sn", "Select a verified camera by product S/N.", "SN"});
    parser.addOption({"save", "Save one registered RGB image from the selected camera.", "file.png"});
    parser.addOption({"project", "Project one native ToF point without a camera.", "X,Y,Z"});
    parser.addOption({"calibration", "Use a compatible ToF-to-RGB calibration JSON.", "file", ":/rgbd/tof_to_rgb.json"});
    parser.process(*app);
    try {
        const auto calibration = loadCalibration(parser.value("calibration"));
        if (!parser.positionalArguments().isEmpty() || (parser.isSet("project") && parser.isSet("save")))
            throw std::invalid_argument("Choose one operation. See --help");
        if (parser.isSet("sn") && (parser.isSet("project") || parser.values("sn").size() != 1
               || parser.value("sn").trimmed().isEmpty()))
            throw std::invalid_argument("Specify one camera S/N for capture only");
        if (parser.isSet("project")) return projectPoint(parser.value("project"), calibration);
        Capture capture(calibration, parser.value("sn").toUtf8());
        int result;
        if (parser.isSet("save")) result = savePair(*app, capture, parser.value("save"));
#ifdef _WIN32
        else result = showPreview(*static_cast<QApplication *>(app.get()), capture);
#else
        else parser.showHelp(2);
#endif
        capture.close();
        return result;
    } catch (const std::exception &error) {
        std::fprintf(stderr, "%s\n", error.what());
        return 1;
    }
}
