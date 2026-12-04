#include "Capture.h"
#include <QApplication>
#include <QCheckBox>
#include <QGridLayout>
#include <QLabel>
#include <QTimer>
#include <QTranslator>

int showPreview(QApplication &app, Capture &capture)
{
    QTranslator chinese;
    if (chinese.load(":/rgbd/zh_CN.qm")) app.installTranslator(&chinese);
    auto tr = [](const char *s) { return QCoreApplication::translate("RgbdOverlay", s); };
    QWidget window;
    window.setWindowTitle(tr("CXWL Depth and Color Registration"));
    window.resize(1100, 580);
    QGridLayout grid(&window);
    QLabel rgb, tof, status;
    QCheckBox overlay(tr("Overlay depth points"));
    overlay.setChecked(true);
    grid.addWidget(new QLabel(tr("Native SDK color"), &window), 0, 0);
    grid.addWidget(new QLabel(tr("ToF depth (90 degrees clockwise, then horizontal flip)"), &window), 0, 1);
    for (auto *panel : {&rgb, &tof}) {
        panel->setAlignment(Qt::AlignCenter);
        panel->setMinimumSize(100, 120);
        panel->setSizePolicy(QSizePolicy::Ignored, QSizePolicy::Ignored);
        panel->setStyleSheet("background:#152127");
    }
    grid.addWidget(&rgb, 1, 0);
    grid.addWidget(&tof, 1, 1);
    grid.addWidget(&status, 2, 0);
    grid.addWidget(&overlay, 2, 1);
    grid.setColumnStretch(0, 3);
    grid.setColumnStretch(1, 1);
    grid.setRowStretch(1, 1);
    QTimer refresh;
    QObject::connect(&refresh, &QTimer::timeout, &window, [&] {
        const auto error = capture.error();
        const auto pair = capture.latestPair();
        if (!pair || !error.isEmpty()) {
            rgb.clear();
            tof.clear();
            status.setText(error.isEmpty() ? tr("Waiting for RGB and matching ToF data...")
                : tr("Camera unavailable. Select a registered camera, close other capture apps and restart. %1").arg(error));
            return;
        }
        const auto image = overlay.isChecked() ? overlayImage(*pair) : pair->rgb;
        rgb.setPixmap(QPixmap::fromImage(image.scaled(rgb.size(), Qt::KeepAspectRatio, Qt::SmoothTransformation)));
        tof.setPixmap(QPixmap::fromImage(pair->tofPreview.scaled(tof.size(), Qt::KeepAspectRatio, Qt::FastTransformation)));
        status.setText(tr("RGB frame %1   ToF frame %2   Projected points %3")
            .arg(pair->rgbSequence).arg(pair->tofSequence).arg(pair->pixels.size()));
    });
    window.show();
    capture.start();
    refresh.start(66);
    return app.exec();
}
