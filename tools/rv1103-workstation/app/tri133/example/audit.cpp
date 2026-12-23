// Independent check from the captured binary FIFO batches and the CSV emitted by the client.
#include "../src/tri.h"
#include <algorithm>
#include <array>
#include <cmath>
#include <cstring>
#include <fstream>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <vector>
#include <iomanip>
#include <string>
using namespace std;
using u64 = uint64_t;
static_assert(sizeof(Raw) == 16 && sizeof(Meta) == 120 && sizeof(Batch) == 432 && sizeof(Image) == 132408 &&
                  sizeof(Header) == 16,
              "unexpected packing");
static u64 delta(u64 x, u64 y) { return x > y ? x - y : y - x; }
static void check(bool valid, const char *reason) {
    if (!valid)
        throw runtime_error(reason);
}
int main(int argc, char **argv) {
    try {
        if (argc != 2)
            throw runtime_error("audit <capture directory>");
        string dir = string(argv[1]) + "/";
        ifstream imu(dir + "imu.bin", ios::binary), csv(dir + "triplets.csv");
        check(imu && csv, "input files");
        Batch b;
        vector<Batch> batches;
        unsigned peak = 0;
        u64 longest = 0;
        while (imu.read((char *)&b, sizeof b)) {
            check(!b.flags && !b.epoch && b.words < 2048 && b.lo < b.hi && b.done <= b.lo, "FIFO state");
            if (!batches.empty()) {
                check(b.first == batches.back().first + 24 && b.done > batches.back().done, "sample gap");
                longest = max(longest, b.done - batches.back().done);
            }
            peak = max(peak, b.words);
            batches.push_back(b);
        }
        check(imu.eof() && !imu.gcount() && batches.size() > 48, "partial batch");
        string line;
        getline(csv, line);
        unsigned rows = 0, passed = 0, streak = 0, over = 0, steady = 0, invalid = 0;
        u64 last = 0, start = 0, last_sof = 0, late = 0, raw_latency = 0, first_ok = 0;
        u64 rt = 0, ri = 0, ti = 0;
        while (getline(csv, line)) {
            replace(line.begin(), line.end(), ',', ' ');
            istringstream in(line);
            u64 seq, rgb_id, frame, rgb, center, ns, id, span, bound, reason, warn, epoch, live, t0, sof, pub,
                host;
            int g[6];
            check(bool(in >> seq >> rgb_id >> frame >> rgb >> center >> ns >> id >> span >> bound >> reason >>
                       warn >> epoch >> live),
                  "invalid row");
            for (auto &v : g)
                check(bool(in >> v), "missing axis");
            check(bool(in >> t0 >> sof >> pub >> host), "timing");
            if (!start)
                start = t0;
            check(start == t0 && rgb > last_sof, "SOF order");
            last_sof = rgb;
            if (!ns || !center) {
                invalid++;
                check(!live, "unmeasured frame delivered");
                streak = 0;
                continue;
            }
            check(id >= batches.front().first && id > last, "duplicate/missing IMU ID");
            u64 ix = id - batches[0].first;
            last = id;
            auto raw = batches.at(size_t(ix / 24)).samples[ix % 24];
            int axes[] = {raw.gx, raw.gy, raw.gz, raw.ax, raw.ay, raw.az};
            check(equal(begin(g), end(g), axes), "wrong six-axis sample");
            auto tick = [&](size_t k) { return batches.at(k / 24).samples[k % 24].tick; };
            int supported = 0;
            for (int i : {-2, -1, 1, 2})
                supported += abs(delta24(tick(size_t(ix + i)), raw.tick) - 24 * i) <= 3;
            check(supported >= 3, "bad hardware tag");
            // A separate least squares fit centered around the selected sample, independent
            // of the board's causal, median-based estimator.
            double x = 0, y = 0, xx = 0, xy = 0;
            unsigned n = 0;
            auto k = size_t(ix / 24);
            for (size_t j = k > 23 ? k - 23 : 0; j < min(batches.size(), k + 24); j++) {
                auto &a = batches[j];
                if (a.hi - a.lo > 420000)
                    continue;
                double u = delta24(a.timer, raw.tick), v = (a.lo + a.hi) * .5;
                if (abs(u) > 19000)
                    continue;
                x += u;
                y += v;
                xx += u * u;
                xy += u * v;
                n++;
            }
            check(n >= 18 && xx * n > x * x, "no clock");
            auto guess = (y * xx - xy * x) / (xx * n - x * x);
            late = max(late, delta(ns, (u64)llround(guess)));
            auto d = max({rgb, center, ns}) - min({rgb, center, ns});
            check(span == d && bound >= d, "span");
            streak = (reason & ~LOCKING) ? 0 : streak + 1;
            check(live == (reason == 0) &&
                      (!live || (streak >= 15 && bound < 5000000 && sof && delta(sof, rgb) < 1000000)),
                  "gate failure");
            if (live) {
                passed++;
                if (!first_ok)
                    first_ok = rgb;
            }
            rows++;
            if (rgb >= start + 30000000000ULL) {
                steady++;
                over += (!live || span >= 5000000);
                rt = max(rt, delta(rgb, center));
                ri = max(ri, delta(rgb, ns));
                ti = max(ti, delta(ns, center));
                if (pub >= rgb)
                    raw_latency = max(raw_latency, pub - rgb);
            }
        }
        // Minimum delivery in [t - 1 s, t) just before a batch completes.
        // Counting the new batch as well would bias a lower bound upward.
        size_t minDelivered = SIZE_MAX, lo = 0;
        const u64 cutoff = start + 30000000000ULL;
        u64 firstBatch = 0;
        for (size_t j = 0; j < batches.size(); ++j) {
            const auto stamp = batches[j].done;
            if (stamp < cutoff)
                continue;
            if (!firstBatch)
                firstBatch = stamp;
            if (stamp > last_sof || stamp - firstBatch < 1000000000ULL)
                continue;
            while (batches[lo].done + 1000000000ULL < stamp)
                ++lo;
            minDelivered = min(minDelivered, (j - lo) * 24);
        }
        cout << fixed << setprecision(6) << "n=" << rows << " accepted=" << passed << " invalid=" << invalid
             << " first_s=" << (first_ok ? (first_ok - start) / 1e9 : -1.) << " steady=" << steady << " fail=" << over
             << " rgb_tof_ms=" << rt / 1e6 << " rgb_imu_ms=" << ri / 1e6 << " tof_imu_ms=" << ti / 1e6
             << " max_second_fit_delta_ms=" << late / 1e6 << " max_publish_delta_ms=" << raw_latency / 1e6
             << " fifo_peak_words=" << peak << " longest_batch_ms=" << longest / 1e6
             << " minimum_before_batch_1s=" << minDelivered << endl;
        return over || invalid || !passed || steady < 4500 || late > 1000000 ? 1 : 0;
    } catch (const exception &e) {
        cerr << e.what() << endl;
        return 2;
    }
}
