#include <cmath>
#include "tri.h"
#include "../include/tri_config.hpp"
static tri::Config profile;
#include "sensor_middleware.h"
#include <algorithm>
#include <atomic>
#include <condition_variable>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <mutex>
#include <thread>
#include <vector>
#include <stdexcept>
#include <csignal>
#include <fcntl.h>
#include <poll.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <unistd.h>
using namespace std;
using u64 = uint64_t;
static volatile sig_atomic_t quit;
static void halt(int) { quit = 1; }
static u64 dist(u64 x, u64 y) { return x > y ? x - y : y - x; }
static u64 now() {
    timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * 1000000000ULL + ts.tv_nsec;
}
static atomic<bool> ending{false}, failed{false};

// A stalled receiver can only lose its own session. Limit userspace backlog to
// 3.5 MB total; never hold VI buffers or the FIFO reader on send.
class Stream {
    int fd = -1;
    mutex mu;
    condition_variable wake;
    deque<vector<uint8_t>> queue;
    size_t pending = 0;
    size_t high_water = 0;
    u64 longest_send = 0;
    bool connected = false, overflow = false, stop = false;
    thread worker;
    unsigned index = 0;
    void serve() {
        while (true) {
            {
                lock_guard<mutex> g(mu);
                if (stop)
                    break;
            }
            pollfd p{fd, POLLIN, 0};
            if (poll(&p, 1, 100) <= 0)
                continue;
            int sock = accept(fd, nullptr, nullptr);
            if (sock < 0)
                continue;
            timeval tv{1, 0};
            setsockopt(sock, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof tv);
            int on = 1;
            setsockopt(sock, IPPROTO_TCP, TCP_NODELAY, &on, sizeof on);
            {
                lock_guard<mutex> g(mu);
                connected = true;
                overflow = false;
            }
            for (;;) {
                vector<uint8_t> v;
                {
                    unique_lock<mutex> g(mu);
                    wake.wait(g, [&] { return stop || overflow || !queue.empty(); });
                    if (overflow || queue.empty())
                        break;
                    v = move(queue.front());
                    queue.pop_front();
                    pending -= v.size();
                }
                u64 started = now();
                size_t at = 0;
                while (at < v.size()) {
                    ssize_t n = send(sock, v.data() + at, v.size() - at, MSG_NOSIGNAL);
                    if (n <= 0)
                        break;
                    at += n;
                }
                longest_send = max(longest_send, now() - started);
                if (at != v.size())
                    break;
            }
            close(sock);
            lock_guard<mutex> g(mu);
            connected = false;
            queue.clear();
            pending = 0;
        }
    }

  public:
    atomic<unsigned> drops{0};
    Stream() {
        fd = socket(AF_INET, SOCK_STREAM, 0);
        int on = 1;
        setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &on, sizeof on);
        sockaddr_in a{};
        a.sin_family = AF_INET;
        a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        a.sin_port = htons(18862);
        if (bind(fd, (sockaddr *)&a, sizeof a) || listen(fd, 1))
            throw runtime_error("18862 busy");
        worker = thread(&Stream::serve, this);
    }
    void put(unsigned kind, const void *data, size_t bytes) {
        lock_guard<mutex> g(mu);
        if (!connected || overflow)
            return;
        if (pending + bytes + sizeof(Header) > 3500000 || queue.size() >= 128) {
            overflow = true;
            drops++;
            wake.notify_one();
            return;
        }
        Header h{TRI_MAGIC, kind | (profile.profile() << 8), (uint32_t)bytes, ++index};
        queue.emplace_back(sizeof h + bytes);
        auto &v = queue.back();
        memcpy(v.data(), &h, sizeof h);
        if (bytes)
            memcpy(v.data() + sizeof h, data, bytes);
        pending += v.size();
        high_water = max(high_water, pending);
        wake.notify_one();
    }
    ~Stream() {
        put(END, nullptr, 0);
        {
            lock_guard<mutex> g(mu);
            stop = true;
            wake.notify_one();
        }
        worker.join();
        printf("STREAM queue_peak=%zu longest_send_us=%llu drops=%u\n", high_water,
               (unsigned long long)(longest_send / 1000), drops.load());
        close(fd);
    }
};
static mutex lock_data;
static condition_variable ready;
struct Phase {
    unsigned frame = 0, rgb_id = 0;
    u64 center = 0, sof = 0;
    bool ok = false;
};
struct Result {
    unsigned seq, frame;
    u64 time;
};
static Phase phases[128];
static Result results[64];
static u64 first_sof = 0;
static deque<Batch> ring;
static unsigned errors = 0;
static u64 field(const char *s, const char *key) {
    auto p = strstr(s, key);
    return p ? strtoull(p + strlen(key), nullptr, 10) : 0;
}
static void phase(const char *s) {
    lock_guard<mutex> g(lock_data);
    if (!strncmp(s, "PHASE_SOF ", 10)) {
        if (!first_sof)
            first_sof = field(s, "event_ns=");
    } else if (!strncmp(s, "MODEL ", 6)) {
        unsigned id;
        unsigned long long center;
        if (sscanf(s, "MODEL %u %llu", &id, &center) == 2)
            phases[id % 128] = {id, 0, center, 0, false};
    } else if (!strncmp(s, "PHASE_CONTROL ", 14)) {
        unsigned id = field(s, "tof_frame=");
        phases[id % 128] = {id, (unsigned)field(s, "rgb_frame="), field(s, "center_ns="), field(s, "rgb_ns="),
                            strstr(s, " rc=0") != nullptr};
    } else if (!strncmp(s, "TOF_ALL ", 8)) {
        unsigned seq = field(s, "\"sequence\":");
        results[seq % 64] = {seq, (unsigned)field(s, "\"frame_number\":"), field(s, "\"monotonic_ns\":")};
        ready.notify_all();
    }
}
static void pump(Stream &stream) {
    int f = open(getenv("TRI_FIFO"), O_RDWR | O_NONBLOCK);
    int c = open(getenv("TRI_PHASE"), O_RDWR | O_NONBLOCK);
    if (f < 0 || c < 0) {
        failed = true;
        return;
    }
    int signal_fd = open((string(getenv("TRI_DIR")) + "/reader").c_str(), O_WRONLY | O_CREAT | O_EXCL, 0600);
    if (signal_fd < 0) {
        failed = true;
        close(f);
        close(c);
        return;
    }
    close(signal_fd);
    u64 last = now();
    string buf;
    while (!ending) {
        pollfd pf[] = {{f, POLLIN, 0}, {c, POLLIN, 0}};
        poll(pf, 2, 25);
        if (pf[0].revents & POLLIN) {
            Batch b;
            if (read(f, &b, sizeof b) != (ssize_t)sizeof b) {
                failed = true;
                break;
            }
            last = now();
            {
                lock_guard<mutex> g(lock_data);
                if (b.flags ||
                    (!ring.empty() && (b.first != ring.back().first + 24 || b.epoch != ring.back().epoch))) {
                    errors++;
                    ring.clear();
                    fprintf(stderr, "IMU discontinuity epoch=%u flags=%u\n", b.epoch, b.flags);
                }
                ring.push_back(b);
                if (ring.size() > 100)
                    ring.pop_front();
                ready.notify_all();
            }
            stream.put(IMU, &b, sizeof b);
        }
        if (pf[1].revents & POLLIN) {
            char chunk[8192];
            int n = read(c, chunk, sizeof chunk);
            if (n > 0)
                buf.append(chunk, n);
            size_t j;
            while ((j = buf.find('\n')) != string::npos) {
                buf[j] = 0;
                phase(buf.c_str());
                buf.erase(0, j + 1);
            }
            if (buf.size() > 16384) {
                failed = true;
                break;
            }
        }
        if (profile.imu == tri::Imu::I2C && now() - last > 2000000000ULL) {
            failed = true;
            break;
        }
    }
    close(f);
    close(c);
}
// Choose a real, distinct sample. No interpolation or nearest-frame substitution.
static bool match(Meta &m, u64 previous) {
    if (ring.size() < 47)
        return false;
    ClockFit c{};
    c.n = 47;
    for (int i = 0; i < 47; i++) {
        const Batch &b = ring[ring.size() - 47 + i];
        c.a[i] = {b.lo, b.hi, b.timer};
    }
    if (!fit(&c))
        return false;
    auto raw = [](int k) { return ring[k / 24].samples[k % 24]; };
    u64 best = 1000000;
    int end = (int)ring.size() * 24;
    for (int k = end - 3; k >= max(2, end - 600); --k) {
        Raw r = raw(k);
        if (fabs(c.b + delta24(r.tick, c.base) * c.k - m.rgb) > 2000000)
            continue;
        u64 id = ring.front().first + k;
        if (id <= previous)
            continue;
        int valid = 0;
        for (int j : {-2, -1, 1, 2})
            valid += abs(delta24(raw(k + j).tick, r.tick) - 24 * j) <= 3;
        u64 ns, lo, hi;
        if (valid < 3 || !project(&c, r.tick, &ns, &lo, &hi) || dist(ns, m.rgb) >= best)
            continue;
        if (max(dist(lo, m.rgb), dist(hi, m.rgb)) >= 1000000)
            continue;
        best = dist(ns, m.rgb);
        m.imu = ns;
        m.imu_seq = id;
        m.axes = r;
        m.epoch = ring.back().epoch;
        if (m.center) {
            m.span = max({m.rgb, m.center, ns}) - min({m.rgb, m.center, ns});
            m.bound = max({m.rgb, m.center, hi}) - min({m.rgb, m.center, lo});
        }
    }
    return m.imu_seq != 0;
}

static void pixels(const sensor_mw::SensorPair &p, Image &out) {
    auto src = p.rgb.nv12;
    auto d = out.nv12;
    for (unsigned y = 0; y < H; y++)
        for (unsigned x = 0; x < W; x++)
            d[y * W + x] = src[y * SCALE * p.rgb.stride + x * SCALE];
    auto uv = src + p.rgb.stride * p.rgb.height;
    d += W * H;
    for (unsigned y = 0; y < H / 2; y++)
        for (unsigned x = 0; x < W; x += 2) {
            d[y * W + x] = uv[y * SCALE * p.rgb.stride + x * SCALE];
            d[y * W + x + 1] = uv[y * SCALE * p.rgb.stride + x * SCALE + 1];
        }
    const unsigned n=p.tof.rows*p.tof.cols;
    memcpy(out.range_q2, p.tof.range_uq2, 2*n);
    memcpy(out.snr, p.tof.snr, n);
    if (profile.signal) memcpy(out.signal, p.tof.signal, 2*n);
    memcpy(out.mask, p.tof.valid_mask, n/8);
}
static int capture(Stream &stream, const char *path, unsigned wanted) {
    sensor_mw::Config cfg;
    cfg.fps = profile.hz;
    const bool with_imu = profile.imu == tri::Imu::I2C;
    const bool active = profile.sync == tri::Sync::Phase;
    cfg.enable_rgb = true;
    cfg.enable_h265 = profile.h265;
    cfg.tof_wait_ms = 1000;
    cfg.tof_socket = path;
    sensor_mw::SensorMiddleware mw(cfg);
    static Image out;
    Meta prev{};
    unsigned streak = 0, good = 0, seen = 0, miss = 0, stable = 0, bad = 0;
    unsigned gaps=0,invalid=0,warnings=0,over=0;
    u64 start_rgb=0,start_tof=0,signals=0;
    u64 peak = 0, used = 0;
    // Tell the controller which SOF actually supplied the VI buffer. At
    // startup the closest SOF may already be one frame ahead of that buffer.
    const string anchor = string(getenv("TRI_DIR")) + "/pair.anchor";
    unsigned contiguous = 0;
    bool anchored = false;
    while (seen < wanted && !quit && !failed) {
        sensor_mw::SensorPair p;
        if (!mw.acquire_pair(p)) {
            if (++miss > 5)
                throw runtime_error("RGB/ToF timeout");
            continue;
        }
        miss = 0;
        Meta m{};
        m.seq = p.tof.sequence;
        m.rgb_id = p.rgb.sequence;
        m.rgb = p.rgb.monotonic_ns;
        m.publish = p.tof.monotonic_ns;
        m.warning = p.tof.warning_flags;
        m.drops = stream.drops.load();
        if (p.rgb.width != 2304 || p.rgb.height != 1296 || p.tof.rows != profile.rows() || p.tof.cols != profile.columns() ||
            p.tof.signal_present != profile.signal)
            m.reason |= BAD_DATA;
        if (!(m.reason & BAD_DATA)) {
            mw.begin_cpu_read(p.rgb);
            if (p.rgb.nv12)
                pixels(p, out);
            else
                m.reason |= BAD_DATA;
            mw.end_cpu_read(p.rgb);
        }
        mw.release(p.rgb);
        {
            unique_lock<mutex> g(lock_data);
            auto &result = results[m.seq % 64];
            ready.wait_for(g, chrono::milliseconds(42), [&] {
                return result.seq == m.seq && result.time == m.publish && (!with_imu || (!ring.empty() &&
                       ring.back().done >= m.rgb + 16000000));
            });
            m.sof0 = first_sof;
            if (result.seq == m.seq && result.time == m.publish) {
                m.frame = result.frame;
                auto f = phases[m.frame % 128];
                if (f.frame == m.frame) {
                    m.center = f.center;
                    m.sof = f.sof;
                    if (!f.ok)
                        m.reason |= NO_PHASE;
                    if (f.ok && (f.rgb_id != m.rgb_id || dist(f.sof, m.rgb) >= 1000000))
                        m.reason |= WRONG_FRAME;
                }
            }
            if (!m.center || !m.sof0 || !m.sof)
                m.reason |= NO_PHASE;
            if (!with_imu && m.center) m.bound=m.span=dist(m.center,m.rgb);
            if (with_imu && !match(m, used))
                m.reason |= NO_IMU;
        }
        if (m.imu_seq)
            used = m.imu_seq;
        if (m.bound >= 5000000)
            m.reason |= EXCEEDS;
        if (seen && (m.seq != prev.seq + 1 || m.rgb_id != prev.rgb_id + 1 || m.frame != prev.frame + profile.frame_step() ||
                     m.epoch != prev.epoch))
            m.reason |= GAP;
        if (active && profile.hz == 15 && !anchored) {
            contiguous = (m.frame && m.center && m.rgb_id && !(m.reason & (GAP | BAD_DATA)))
                         ? contiguous + 1 : 0;
            // While the controller is warming up, VI/ToF may still skip a
            // result. Keep only the latest continuous candidate in tmpfs.
            // The controller latches once, and never rematches after lock.
            if (m.sof || (m.sof0 && m.rgb >= m.sof0 + 30000000000ULL)) {
                anchored = true;
            } else if (!contiguous) {
                unlink(anchor.c_str());
            } else if (contiguous >= 8 && m.sof0 && m.rgb >= m.sof0 + 7000000000ULL) {
                string tmp = anchor + ".tmp";
                FILE *a = fopen(tmp.c_str(), "w");
                if (!a) throw runtime_error("create startup mapping");
                int n = fprintf(a, "%u %u %llu\n", m.frame, m.rgb_id, (unsigned long long)m.rgb);
                if (fclose(a) || n < 0 || rename(tmp.c_str(), anchor.c_str()))
                    throw runtime_error("publish startup mapping");
            }
        }
        streak = m.reason ? 0 : min(15u, streak + 1);
        m.streak = streak;
        if (streak < 15)
            m.reason |= LOCKING;
        ++seen;
        if (seen==1) {start_rgb=m.rgb;start_tof=m.publish;}
        gaps+=!!(m.reason & GAP);
        over+=!!(m.reason & EXCEEDS);
        invalid+=!!(m.reason & BAD_DATA);
        warnings+=!!m.warning;
        if (!(m.reason & BAD_DATA))
            for(unsigned k=0;k<profile.rows()*profile.columns();k++) signals+=out.signal[k];
        prev = m;
        if (m.sof0 && m.rgb >= m.sof0 + 30000000000ULL) {
            stable++;
            bad += !!m.reason;
            peak = max(peak, m.bound);
        }
        if (!active && !(m.reason & BAD_DATA)) {
            out.m = m;
            stream.put(PREVIEW, &out, sizeof out);
        } else if (m.reason)
            stream.put(DIAG, &m, sizeof m);
        else {
            out.m = m;
            stream.put(FRAME, &out, sizeof out);
            good++;
        }
        if (seen % 450 == 0 || m.warning)
            printf("TRI seq=%u steady=%u rejected=%u warn=%u\n", m.seq, stable, bad, m.warning);
    }
    lock_guard<mutex> g(lock_data);
    if(seen>1) printf("PROFILE_STATS rgb_pairs_hz=%.4f tof_pairs_hz=%.4f gaps=%u invalid=%u warnings=%u over=%u signal_sum=%llu\n",
        (seen-1)*1e9/(prev.rgb-start_rgb),(seen-1)*1e9/(prev.publish-start_tof),gaps,invalid,warnings,over,(unsigned long long)signals);
    printf(
        "SUMMARY frames=%u delivered=%u steady=%u rejected=%u worst_bound_ns=%llu imu_errors=%u drops=%u\n",
        seen, good, stable, bad, (unsigned long long)peak, errors, stream.drops.load());
    return failed || (!quit && seen < wanted) ? 1 : 0;
}
int main(int argc, char **argv) {
    if (argc != 4 || !getenv("TRI_PHASE") || !getenv("TRI_FIFO"))
        return 2;
    signal(SIGTERM, halt);
    signal(SIGINT, halt);
    setvbuf(stdout, nullptr, _IOLBF, 0);
    try {
        if (!getenv("TRI_PROFILE")) return 2;
        profile = tri::Config::decode(strtoul(getenv("TRI_PROFILE"),nullptr,10));
        profile.h265 = getenv("TRI_H265") && !strcmp(getenv("TRI_H265"), "1");
        profile.validate();
        Stream stream;
        thread reader(pump, ref(stream));
        int result = 1;
        try {
            result = capture(stream, argv[2], strtoul(argv[3], nullptr, 10));
        } catch (const exception &e) {
            fprintf(stderr, "capture: %s\n", e.what());
        }
        ending = true;
        reader.join();
        return result;
    } catch (const exception &e) {
        fprintf(stderr, "tri: %s\n", e.what());
        return 1;
    }
}
