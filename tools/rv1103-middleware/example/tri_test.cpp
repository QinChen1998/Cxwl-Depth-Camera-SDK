#define NOMINMAX
#include "reader.hpp"
#include <windows.h>
#include <algorithm>
#include <fstream>
#include <iostream>
#include <string>
#include <memory>
#include <deque>
#include <vector>
#include <cmath>
#include <iomanip>
#include <array>
using namespace std;
using u64 = uint64_t;
struct WindowData {
    uint32_t rgb[W * H], depth[W * H];
    Raw raw{};
    double rate = 0, hz = 0;
    Meta m{};
    bool locked = false, preview = false;
    tri::Config config;
};
static WindowData dataView;
static unsigned paints = 0;
static uint32_t color(int r, int g, int b) {
    return (clamp(r, 0, 255) << 16) | (clamp(g, 0, 255) << 8) | clamp(b, 0, 255);
}
static void convert(const Image &im) {
    auto d = im.nv12;
    for (int y = 0; y < H; y++)
        for (int x = 0; x < W; x++) {
            int i = y * W + x, j = W * H + (y / 2) * W + (x & ~1);
            int a = 298 * (d[i] - 16), u = d[j] - 128, v = d[j + 1] - 128;
            dataView.rgb[i] = color((a + 409 * v) >> 8, (a - 100 * u - 208 * v) >> 8, (a + 516 * u) >> 8);
            int k = (y * dataView.config.rows() / H) * dataView.config.columns() +
                    x * dataView.config.columns() / W;
            int t = min(1020, int(im.range_q2[k]) * 1020 / 12000);
            dataView.depth[i] = (im.mask[k / 8] & (1 << (k % 8)))
                                    ? color(384 - abs(t - 255), 384 - abs(t - 510), 384 - abs(t - 765))
                                    : 0;
        }
}
static LRESULT CALLBACK wnd(HWND w, UINT msg, WPARAM wp, LPARAM lp) {
    if (msg == WM_ERASEBKGND)
        return 1;
    if (msg == WM_PAINT) {
        PAINTSTRUCT paint;
        auto dc = BeginPaint(w, &paint);
        auto mem = CreateCompatibleDC(dc);
        auto bitmap = CreateCompatibleBitmap(dc, 1188, 552);
        auto old = SelectObject(mem, bitmap);
        RECT r{0, 0, 1188, 552};
        auto bg = CreateSolidBrush(RGB(16, 28, 44));
        FillRect(mem, &r, bg);
        DeleteObject(bg);
        SetBkMode(mem, TRANSPARENT);
        static auto font = CreateFontA(-21, 0, 0, 0, FW_MEDIUM, 0, 0, 0, DEFAULT_CHARSET, 0, 0,
                                       CLEARTYPE_QUALITY, 0, "Consolas");
        SelectObject(mem, font);
        auto label = [&](int x, int y, COLORREF c, const char *s) {
            SetTextColor(mem, c);
            TextOutA(mem, x, y, s, (int)strlen(s));
        };
        auto fg = RGB(230, 239, 250), teal = RGB(76, 225, 192), blue = RGB(129, 192, 255);
        label(12, 12, fg, "RGB    SC3336   /   384 x 216");
        char title[92];
        snprintf(title, sizeof title, "TMF8829  %s  %s  signal %s  0-3m", dataView.config.resolution_name(),
                 dataView.config.accuracy_name(), dataView.config.signal ? "on" : "off");
        label(600, 12, fg, title);
        auto &q = dataView;
        if (q.locked || q.preview) {
            BITMAPINFO b{};
            auto &h = b.bmiHeader;
            h.biSize = sizeof h;
            h.biWidth = W;
            h.biHeight = -H;
            h.biPlanes = 1;
            h.biBitCount = 32;
            for (int i = 0; i < 2; i++)
                StretchDIBits(mem, 12 + 588 * i, 48, 576, 324, 0, 0, W, H, i ? q.depth : q.rgb, &b,
                              DIB_RGB_COLORS, SRCCOPY);
            paints++;
        } else
            label(345, 188, RGB(246, 192, 89), "ALIGNING   /   Waiting for 15 good frames");
        char line[180];
        snprintf(line, sizeof line, "%s    RGB #%u    ToF #%u    IMU #%llu    span %.3f ms    flags 0x%02X",
                 q.preview  ? "UNSYNCED"
                 : q.locked ? "LOCKED"
                            : "WAIT",
                 q.m.rgb_id, q.m.seq, (unsigned long long)q.m.imu_seq, q.m.span / 1e6, q.m.reason);
        label(14, 390, q.locked ? teal : RGB(246, 192, 89), line);
        auto a = q.raw;
        snprintf(line, sizeof line, "ACC   g       X %+8.4f      Y %+8.4f      Z %+8.4f", a.ax * .000061,
                 a.ay * .000061, a.az * .000061);
        label(14, 430, fg, q.config.imu == tri::Imu::Off ? "IMU OFF" : line);
        snprintf(line, sizeof line, "GYRO  deg/s   X %+8.3f      Y %+8.3f      Z %+8.3f", a.gx * .00875,
                 a.gy * .00875, a.gz * .00875);
        if (q.config.imu != tri::Imu::Off)
            label(14, 468, fg, line);
        snprintf(line, sizeof line,
                 "FIFO %.2f Hz     RGB + ToF %.3f Hz     warning 0x%02X     batch 24    /    no decimation",
                 q.rate, q.hz, q.m.warning);
        label(14, 511, blue, line);
        RECT client;
        GetClientRect(w, &client);
        StretchBlt(dc, 0, 0, client.right, client.bottom, mem, 0, 0, 1188, 552, SRCCOPY);
        SelectObject(mem, old);
        DeleteObject(bitmap);
        DeleteDC(mem);
        EndPaint(w, &paint);
        return 0;
    }
    if (msg == WM_CLOSE) {
        ShowWindow(w, SW_HIDE);
        return 0;
    }
    return DefWindowProc(w, msg, wp, lp);
}
static HWND open_view() {
    WNDCLASSA wc{};
    wc.hInstance = GetModuleHandle(nullptr);
    wc.lpfnWndProc = wnd;
    wc.lpszClassName = "TriMonitor";
    wc.hCursor = LoadCursor(nullptr, IDC_ARROW);
    RegisterClassA(&wc);
    auto h = CreateWindowA(wc.lpszClassName, "RV1103   /   Three-sensor middleware test",
                           WS_OVERLAPPEDWINDOW | WS_VISIBLE, CW_USEDEFAULT, CW_USEDEFAULT, 1204, 591, nullptr,
                           nullptr, wc.hInstance, nullptr);
    if (!h)
        throw runtime_error("window creation failed");
    ShowWindow(h, SW_SHOWNORMAL);
    UpdateWindow(h);
    return h;
}
static u64 diff(u64 a, u64 b) { return a > b ? a - b : b - a; }
struct Stats {
    unsigned n = 0, ok = 0, missing = 0, over = 0, gaps = 0, warnings = 0, invalid = 0;
    u64 first = 0, last = 0, firsttof = 0, lasttof = 0, bound = 0, peak = 0, at = 0;
    vector<u64> spans;
    void add(const Meta &m, bool delivered, bool gap, bool wrong, bool imu) {
        if (!n) {
            first = m.rgb;
            firsttof = m.center;
        }
        n++;
        ok += delivered;
        last = m.rgb;
        lasttof = m.center;
        gaps += gap;
        warnings += !!m.warning;
        invalid += wrong;
        if (!m.center || (imu && !m.imu)) {
            missing++;
            return;
        }
        over += m.span >= 5000000;
        bound = max(bound, m.bound);
        if (m.span > peak) {
            peak = m.span;
            at = m.seq;
        }
        spans.push_back(m.span);
    }
    double seconds() const { return (last - first) / 1e9; }
    void print(const char *label) {
        sort(spans.begin(), spans.end());
        cout << label << " n=" << n << " ok=" << ok << " seconds=" << seconds() << " over=" << over
             << " missing=" << missing << " gaps=" << gaps << " invalid=" << invalid
             << " warning=" << warnings
             << " p99_ms=" << (spans.empty() ? 0 : spans[(spans.size() * 99 - 1) / 100] / 1e6)
             << " max_ms=" << peak / 1e6 << " worst_seq=" << at << " bound_ms=" << bound / 1e6
             << " fps=" << (last > first ? (n - 1) / seconds() : 0)
             << " tof_hz=" << (firsttof && lasttof > firsttof ? (n - 1) * 1e9 / (lasttof - firsttof) : 0)
             << endl;
    }
};

int main(int argc, char **argv) {
    try {
        if (argc != 4) {
            cerr << "tri_test PORT FRAMES show|headless\n";
            return 2;
        }
        const unsigned planned = stoul(argv[2]);
        HWND w = string(argv[3]) == "show" ? open_view() : nullptr;
        ofstream csv("triplets.csv"), wire("imu.bin", ios::binary);
        if (!csv || !wire)
            throw runtime_error("cannot open logs");
        csv << "seq,rgb_id,frame,rgb_ns,center_ns,imu_ns,imu_seq,span_ns,bound_ns,flags,warning,epoch,"
               "delivered,gx,gy,gz,ax,ay,az,sof0,sof,publish_ns,host_us\n";
        auto reader = make_unique<Reader>((unsigned short)stoul(argv[1]));
        auto &r = *reader;
        Stats boot, steady;
        Meta last{};
        deque<Batch> history;
        unsigned discontinuities = 0, raw_errors = 0, show = 0;
        u64 first = 0, done = 0, n = 0, first_ok = 0, base = 0, last_imu = 0, min1 = UINT64_MAX, ns0 = 0,
            ns1 = 0, ni = 0;
        deque<u64> stamps;
        double host_first = 0, host_last = 0;
        uint64_t valid_depth = 0, signal_sum = 0;
        unsigned previews = 0;
        while (r.next()) {
            auto host =
                chrono::duration_cast<chrono::microseconds>(chrono::steady_clock::now().time_since_epoch())
                    .count();
            if (w) {
                MSG msg;
                while (PeekMessage(&msg, nullptr, 0, 0, PM_REMOVE)) {
                    TranslateMessage(&msg);
                    DispatchMessage(&msg);
                }
            }
            if (r.h.kind == IMU) {
                auto &b = r.batch;
                wire.write((char *)&b, sizeof b);
                if (!n) {
                    first = b.done;
                    base = b.first;
                    host_first = (double)host;
                }
                if ((!history.empty() &&
                     (b.first != history.back().first + N_IMU || b.epoch != history.back().epoch)) ||
                    b.flags || b.done <= done || b.words >= 2048)
                    discontinuities++;
                n += 24;
                done = b.done;
                host_last = (double)host;
                if (last.sof0 && done >= last.sof0 + 30000000000ULL) {
                    if (!ni)
                        ns0 = done;
                    ns1 = done;
                    ni += 24;
                    stamps.push_back(done);
                    while (done - stamps.front() >= 1000000000)
                        stamps.pop_front();
                    if (done - ns0 >= 1000000000)
                        min1 = min(min1, u64((stamps.size() - 1) * 24));
                }
                history.push_back(b);
                if (history.size() > 160)
                    history.pop_front();
                if (n > 24)
                    dataView.rate = (n - 24) * 1e9 / (done - first);
                continue;
            }
            dataView.config = r.config;
            dataView.preview = r.h.kind == PREVIEW;
            if (dataView.preview) {
                if (!any_of(begin(r.image.nv12), begin(r.image.nv12) + W * H,
                            [](uint8_t v) { return v != 0; }))
                    throw runtime_error("empty preview");
                if (w)
                    convert(r.image);
            }
            auto &m = r.image.m;
            bool live = r.h.kind == FRAME;
            bool warm = m.rgb < m.sof0 + 30000000000ULL;
            bool gap = last.seq && (m.rgb_id != last.rgb_id + 1 || m.seq != last.seq + 1 ||
                                    m.frame != last.frame + r.config.frame_step() || m.rgb <= last.rgb);
            bool wrong =
                (!m.sof0 || m.drops || (live != (m.reason == 0)) || (last.sof0 && last.sof0 != m.sof0));
            if (m.imu_seq) {
                bool found = false;
                for (auto &b : history)
                    if (m.imu_seq >= b.first && m.imu_seq < b.first + 24) {
                        found = !memcmp(&m.axes, &b.samples[m.imu_seq - b.first], sizeof(Raw));
                        break;
                    }
                if (!found || m.imu_seq <= last_imu) {
                    wrong = true;
                    raw_errors++;
                }
                last_imu = m.imu_seq;
            }
            if (live || dataView.preview) {
                unsigned zones = r.config.columns() * r.config.rows();
                previews += dataView.preview;
                for (unsigned i = 0; i < zones; i++) {
                    valid_depth += !!(r.image.mask[i / 8] & (1u << (i % 8)));
                    signal_sum += r.image.signal[i];
                    if (!r.config.signal && r.image.signal[i])
                        throw runtime_error("unexpected signal payload");
                }
                for (unsigned i = zones; i < Z; i++)
                    if (r.image.range_q2[i] || r.image.snr[i] || r.image.signal[i] || r.image.mask[i / 8])
                        throw runtime_error("invalid depth padding");
            }
            if (live) {
                auto span = max({m.rgb, m.imu, m.center}) - min({m.rgb, m.imu, m.center});
                if (r.config.imu == tri::Imu::Off)
                    span = diff(m.rgb, m.center);
                if (span != m.span || m.bound < span || m.bound >= 5000000 ||
                    (r.config.imu == tri::Imu::I2C && !m.imu_seq) || m.streak < 15 ||
                    diff(m.sof, m.rgb) >= 1000000)
                    wrong = true;
                if (!first_ok)
                    first_ok = m.rgb;
                if (!any_of(begin(r.image.nv12), begin(r.image.nv12) + W * H,
                            [](uint8_t v) { return v > 0; }))
                    wrong = true;
                if (w)
                    convert(r.image);
            }
            (warm ? boot : steady).add(m, live, gap, wrong, r.config.imu == tri::Imu::I2C);
            auto &a = m.axes;
            csv << m.seq << ',' << m.rgb_id << ',' << m.frame << ',' << m.rgb << ',' << m.center << ','
                << m.imu << ',' << m.imu_seq << ',' << m.span << ',' << m.bound << ',' << m.reason << ','
                << m.warning << ',' << m.epoch << ',' << live << ',' << a.gx << ',' << a.gy << ',' << a.gz
                << ',' << a.ax << ',' << a.ay << ',' << a.az << ',' << m.sof0 << ',' << m.sof << ','
                << m.publish << ',' << host << '\n';
            last = m;
            if (w) {
                dataView.locked = live;
                dataView.m = m;
                dataView.raw = live ? a : history.empty() ? Raw{} : history.back().samples[23];
                if (steady.n > 1)
                    dataView.hz = (steady.n - 1) / steady.seconds();
                InvalidateRect(w, nullptr, FALSE);
                UpdateWindow(w);
                show += live || dataView.preview;
            }
            if ((steady.n + boot.n) % 450 == 0) {
                csv.flush();
                wire.flush();
                cout << "progress " << steady.n + boot.n << " locked=" << steady.ok
                     << " max_ms=" << steady.peak / 1e6 << " imu=" << dataView.rate << " samples=" << n
                     << endl;
            }
        }
        wire.flush();
        csv.flush();
        cout << fixed << setprecision(6);
        boot.print("boot");
        steady.print("steady");
        double rate = ni > 24 ? (ni - 24) * 1e9 / (ns1 - ns0) : 0;
        cout << "samples=" << n << " first_sample=" << base << " imu_hz=" << rate
             << " host_hz=" << (n > 24 ? (n - 24) * 1e6 / (host_last - host_first) : 0)
             << " min_1s=" << (min1 == UINT64_MAX ? 0 : min1) << " discontinuities=" << discontinuities
             << " sample_errors=" << raw_errors
             << " first_locked_s=" << (first_ok ? (first_ok - last.sof0) / 1e9 : -1) << " displayed=" << show
             << " paints=" << paints << endl;
        cout << "previews=" << previews << " valid_depth=" << valid_depth << " signal_sum=" << signal_sum
             << endl;
        cout << "profile=--tof-hz " << r.config.hz << " --tof-accuracy "
             << r.config.accuracy_name() << " --sync-mode "
             << r.config.sync_name() << " --imu " << (r.config.imu == tri::Imu::I2C ? "i2c" : "off")
             << " --tof-period-ms " << r.config.period() << " --frames " << planned
             << " --tof-resolution " << r.config.resolution_name() << " --tof-signal "
             << (r.config.signal ? "on" : "off") << endl;
        if (r.config.period() == 34 || r.config.sync != tri::Sync::Phase || r.config.imu == tri::Imu::Off ||
            planned < r.config.hz * 300) {
            cout << "RESULT=FUNCTION_ONLY" << endl;
            return wire && csv && steady.n + boot.n == planned ? 0 : 2;
        }
        bool ok = wire && csv && valid_depth && (r.config.signal ? signal_sum > 0 : signal_sum == 0) &&
                  steady.seconds() >= 300 && steady.n >= r.config.hz * 300 &&
                  steady.ok == steady.n && !steady.gaps && !steady.invalid && !steady.missing &&
                  !steady.over && !discontinuities && !raw_errors && rate >= 1704 &&
                  steady.n + boot.n == planned && (!w || paints >= steady.ok + boot.ok);
        cout << "RESULT=" << (ok ? "PASS" : "FAIL") << endl;
        return ok ? 0 : 1;
    } catch (const exception &e) {
        cerr << e.what() << endl;
        return 2;
    }
}
