#define _POSIX_C_SOURCE 200809L
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <fcntl.h>
#include <unistd.h>
#include <poll.h>
#include <time.h>
#include <math.h>
#include <signal.h>
#include <sys/ioctl.h>
#include <linux/videodev2.h>
static volatile sig_atomic_t stop;
static void sig(int s) {
    (void)s;
    stop = 1;
}
static unsigned long long ns(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (unsigned long long)t.tv_sec * 1000000000ULL + t.tv_nsec;
}
static unsigned long long val(const char *s, const char *k) {
    const char *p = strstr(s, k);
    return p ? strtoull(p + strlen(k), 0, 10) : 0;
}
static unsigned hex32(const char *p) {
    unsigned v = 0, b;
    for (int i = 0; i < 4; i++) {
        if (sscanf(p + 2 * i, "%2x", &b) != 1)
            return 0;
        v |= b << (8 * i);
    }
    return v;
}
#include "phase_schedule.h"
int main(void) {
    setvbuf(stdout, 0, _IOLBF, 0);
    signal(SIGINT, sig);
    signal(SIGTERM, sig);
    int c = open("/dev/v4l-subdev2", O_RDWR), s = open("/dev/v4l-subdev3", O_RDONLY | O_NONBLOCK);
    struct v4l2_control b = {.id = V4L2_CID_VBLANK};
    if (c < 0 || s < 0 || ioctl(c, VIDIOC_G_CTRL, &b))
        return 1;
    const int fast = getenv("TRI_HZ") && !strcmp(getenv("TRI_HZ"), "30");
    const char *res = getenv("TRI_RESOLUTION");
    const int split = res && (!strcmp(res,"32x32") || !strcmp(res,"48x32"));
    const unsigned step = getenv("TRI_STEP") ? atoi(getenv("TRI_STEP")) : 0;
    if (!res || step != (split ? 2u : 1u)) return 1;
    // Equal-duration integrations: 2 per full low-resolution result,
    // 4 or 6 per high-resolution half. Keep the legacy 30 Hz 16x16 model.
    const double center_factor = split ? (!strcmp(res,"32x32") ? 2.0/3 : .6)
                                        : (fast && !strcmp(res,"16x16") ? .6 : 1.0);
    unsigned footer_samples = 0;
    const int base = fast ? 64 : 1424;
    const int active = getenv("TRI_SYNC") && !strcmp(getenv("TRI_SYNC"), "phase");
    int original = b.value;
    struct v4l2_event_subscription sub = {.type = V4L2_EVENT_FRAME_SYNC};
    if (ioctl(s, VIDIOC_SUBSCRIBE_EVENT, &sub))
        return 2;
    b.value = base;
    if (ioctl(c, VIDIOC_S_CTRL, &b))
        return 3;
    double xs[64] = {0}, ys[64] = {0}, ds[64] = {0};
    unsigned count = 0, pos = 0;
    double scale = 8000, intercept = 0, half = 0, lastcenter = 0, period = fast ? 33333333 : 66666667;
    unsigned halfnum = 0, anchor_tof = 0, anchor_rgb = 0, last_frame = 0;
    unsigned long long sof[256] = {0}, started = ns();
    unsigned sofn[256] = {0};
    struct schedule_phase phase = {0};
    const int scheduled = getenv("RV1103_TOF_SCHEDULE_PATH") != NULL;
    int fit_valid = 0;
    unsigned long long configured_ns = 0;
    const char *ready = getenv("SYNC_AE_READY_FILE");
    char line[4096];
    int used = 0, rc = 0, configured = 0;
    printf(
        "PHASE_BEGIN original=%d resolution=%s step=%u factor=%.6f causal_clock=64_pairs fixed_mapping=1to1\n",
        original,res,step,center_factor);
    while (!stop) {
        struct pollfd p[2] = {{0, POLLIN, 0}, {s, POLLPRI, 0}};
        if (poll(p, 2, 1000) < 0)
            continue;
        if (p[1].revents & POLLPRI) {
            struct v4l2_event e = {0};
            if (!ioctl(s, VIDIOC_DQEVENT, &e)) {
                unsigned f = e.u.frame_sync.frame_sequence;
                last_frame = f;
                sofn[f % 256] = f;
                sof[f % 256] = (unsigned long long)e.timestamp.tv_sec * 1000000000ULL + e.timestamp.tv_nsec;
                printf("PHASE_SOF frame=%u event_ns=%llu receive_ns=%llu\n", f, sof[f % 256], ns());
                if (!configured && ns() - started > 5000000000ULL && (!ready || access(ready, R_OK) == 0)) {
                    b.value = base;
                    int r = ioctl(c, VIDIOC_S_CTRL, &b);
                    printf("PHASE_CONFIGURE vblank=%d rc=%d\n", base, r);
                    if (r) {
                        rc = 6;
                        break;
                    }
                    configured = 1;
                    configured_ns = ns();
                }
            }
        }
        if (p[0].revents & (POLLIN | POLLHUP)) {
            char input[8192];
            int got = read(0, input, sizeof(input));
            if (got <= 0)
                break;
            for (int z = 0; z < got; z++) {
                char ch = input[z];
                if (ch != '\n') {
                    if (used < (int)sizeof(line) - 1)
                        line[used++] = ch;
                    continue;
                }
                line[used] = 0;
                used = 0;
                if (!strncmp(line,"TOF_PRESET ",11) || !strncmp(line,"IRQ_DRIVEN_READY",16) ||
                    strstr(line,"ERROR") || strstr(line,"MISMATCH") || strstr(line,"WARNING"))
                    fprintf(stderr,"%s\n",line);
                puts(line);
                if (!strncmp(line,"TOF_FOOTER ",11) && footer_samples++ < 6)
                    fprintf(stderr,"%s\n",line);
                if (!active) continue;
                if (scheduled && !strncmp(line, "TOF_SCHED_ARM ", 14)) {
                    memset(&phase, 0, sizeof(phase));
                    phase.generation = val(line, "generation=");
                    phase.target_index = val(line, "target_index=");
                    phase.target_ns = val(line, "target_ns=");
                    count = pos = fit_valid = 0;
                    half = lastcenter = 0;
                    halfnum = anchor_tof = anchor_rgb = 0;
                    period = fast ? 33333333 : 66666667;
                }
                if (scheduled && !strncmp(line, "TOF_SCHED_START ", 16) && phase.generation &&
                    val(line, "generation=") == phase.generation && strstr(line, " spi_rc=0 rc=0"))
                    phase.start_ns = val(line, "spi_before_ns=");
                if (scheduled && !phase.start_ns)
                    continue;
                if (scheduled && !strncmp(line, "TOF_ALL ", 8))
                    schedule_confirm_first(&phase, line);
                if (!strncmp(line, "CLOCK_PAIR ", 11)) {
                    double before = val(line, "before_ns="), after = val(line, "after_ns=");
                    xs[pos] = val(line, "sensor_tick=");
                    ys[pos] = (before + after) / 2;
                    ds[pos] = after - before;
                    pos = (pos + 1) % 64;
                    if (count < 64)
                        count++;
                    if (count == 32)
                        printf("PHASE_CLOCK_READY count=%u\n", count);
                    if (count >= 16) {
                        double x0 = xs[(pos + 63) % 64], y0 = ys[(pos + 63) % 64], w = 0, mx = 0, my = 0;
                        for (unsigned i = 0; i < count; i++)
                            if (ds[i] < 1000000) {
                                double q = 1.0 / ((ds[i] + 16000) * (ds[i] + 16000));
                                w += q;
                                mx += q * (xs[i] - x0);
                                my += q * (ys[i] - y0);
                            }
                        if (w) {
                            mx /= w;
                            my /= w;
                            double xx = 0, xy = 0;
                            for (unsigned i = 0; i < count; i++)
                                if (ds[i] < 1000000) {
                                    double q = 1.0 / ((ds[i] + 16000) * (ds[i] + 16000)),
                                           dx = xs[i] - x0 - mx;
                                    xx += q * dx * dx;
                                    xy += q * dx * (ys[i] - y0 - my);
                                }
                            if (xx > 0) {
                                double a = xy / xx;
                                if (a > 7500 && a < 8500) {
                                    scale = a;
                                    intercept = y0 + my - scale * (x0 + mx);
                                    fit_valid = 1;
                                }
                            }
                        }
                    }
                    if (scheduled && count >= 32 && fit_valid)
                        schedule_emit_first(&phase, count, scale, intercept);
                }
                if (!strncmp(line, "TOF_FOOTER ", 11) && (scheduled || count >= 32)) {
                    const char *h = strstr(line, "footer_hex=");
                    if (!h || strlen(h + 11) < 16)
                        continue;
                    h += 11;
                    unsigned t0 = hex32(h), tl = hex32(h + 8), f = val(line, "frame_number="),
                             layout = val(line, "layout=");
                    if (scheduled) {
                        schedule_footer(&phase, f, layout, t0, tl);
                        if (count < 32 || !fit_valid || phase.announced != 1)
                            continue;
                    }
                    if (f % 100 == 0)
                        printf("PHASE_FOOT_CHECK frame=%u count=%u layout=%u halfnum=%u configured=%d "
                               "elapsed=%llu\n",
                               f, count, layout, halfnum, configured, ns() - started);
                    double start = intercept + scale * t0, span = (unsigned)(tl - t0) * scale,
                           center = start + span * center_factor;
                    if (!fit_valid || !t0 || !tl || !span || span >= 200000000) {
                        half = 0;
                        continue;
                    }
                    if (split && !(layout & 64)) {
                        half = center;
                        halfnum = f;
                        continue;
                    }
                    if (split && (!half || halfnum + 1 != f))
                        continue;
                    if (split) {
                        if (center <= half || center-half >= 200000000) { half = 0; continue; }
                        center = (half + center) / 2;
                        half = 0;
                    }
                    if (lastcenter) {
                        double d = center - lastcenter;
                        if (fast ? (d>30000000 && d<37500000) : (d > 60000000 && d < 75000000))
                            period = .98 * period + .02 * d;
                    }
                    lastcenter = center;
                    printf("MODEL %u %.0f\n", f, center);
                    if (!configured || ns() - configured_ns < 5000000000ULL)
                        continue;
                    if (!anchor_tof)
                        printf("PHASE_MODEL count=%u tof_frame=%u center_ns=%.0f latest_rgb=%u "
                               "latest_ns=%llu slope=%.6f intercept=%.0f t0=%u tl=%u\n",
                               count, f, center, last_frame, sof[last_frame % 256], scale, intercept, t0, tl);
                    if (!anchor_tof && !fast && !scheduled) {
                        // Anchor only once. Confirm the capture PTS against the
                        // real SOF ring before advancing IDs in a fixed ratio.
                        char path[512];
                        const char *dir = getenv("TRI_DIR");
                        if (!dir || snprintf(path,sizeof(path),"%s/pair.anchor",dir) >= (int)sizeof(path)) {
                            rc = 7; stop = 1; break;
                        }
                        FILE *a = fopen(path, "r");
                        if (!a) continue;
                        unsigned tf, rgb;
                        unsigned long long pts;
                        int n = fscanf(a,"%u %u %llu",&tf,&rgb,&pts);
                        fclose(a);
                        if (n != 3 || !tf || tf > f || (f-tf)%step ||
                            sofn[rgb%256] != rgb || !sof[rgb%256] ||
                            fabs((double)sof[rgb%256]-pts) >= 1000000) {
                            fprintf(stderr,"ERROR invalid startup RGB/ToF mapping\n");
                            rc = 7; stop = 1; break;
                        }
                        if (f-tf > 3*step || sofn[(rgb+(f-tf)/step)%256] != rgb+(f-tf)/step)
                            continue;
                        anchor_tof = tf;
                        anchor_rgb = rgb;
                        fprintf(stderr,"PAIR_ANCHOR tof_frame=%u rgb_frame=%u pts_ns=%llu step=%u\n",
                                tf,rgb,pts,step);
                    }
                    if (!anchor_tof) {
                        double best = 1e20;
                        for (unsigned i = 0; i < 256; i++)
                            // At 30 Hz the sensor is already at minimum VBLANK.
                            // Anchor once on the earlier SOF so initial error can
                            // be corrected by lengthening frames. Never re-pair.
                            if (sof[i] && (!fast || sof[i] <= center) &&
                                fabs((double)sof[i] - center) < best) {
                                best = fabs((double)sof[i] - center);
                                anchor_rgb = sofn[i];
                            }
                        if (best > 100000000)
                            continue;
                        anchor_tof = f;
                        printf("PHASE_ANCHOR tof_frame=%u rgb_frame=%u\n", f, anchor_rgb);
                    }
                    unsigned long long target_index = 0;
                    if (scheduled && schedule_slot(&phase, f, &target_index))
                        continue;
                    if ((f - anchor_tof) % step) continue;
                    unsigned target = anchor_rgb + (f - anchor_tof) / step;
                    if (sofn[target % 256] != target) {
                        printf("PHASE_MISSING tof_frame=%u target_rgb=%u latest_rgb=%u", f, target,
                               last_frame);
                        if (scheduled)
                            printf(" generation=%u target_index=%llu", phase.generation, target_index);
                        putchar('\n');
                        continue;
                    }
                    double error = (double)sof[target % 256] - center;
                    double adjust = -.20 * error;
                    if (adjust > 4000000)
                        adjust = 4000000;
                    if (adjust < -4000000)
                        adjust = -4000000;
                    int v = (int)llround((period + adjust) / (33333333.333 / 1360.0)) - 1296;
                    if (v < (fast ? 64 : 1200))
                        v = fast ? 64 : 1200;
                    if (v > (fast ? 285 : 1650))
                        v = fast ? 285 : 1650;
                    b.value = v;
                    unsigned long long before = ns();
                    int r = 0;
                    if (!getenv("SYNC_PHASE_OPEN_LOOP"))
                        r = ioctl(c, VIDIOC_S_CTRL, &b);
                    else
                        v = 1424;
                    unsigned long long after = ns();
                    printf(
                        "PHASE_CONTROL tof_frame=%u rgb_frame=%u center_ns=%.0f rgb_ns=%llu error_ms=%.6f "
                        "period_ns=%.0f slope=%.6f vblank=%d write_before_ns=%llu write_after_ns=%llu rc=%d",
                        f, target, center, sof[target % 256], error / 1e6, period, scale, v, before, after,
                        r);
                    if (scheduled)
                        printf(" generation=%u target_index=%llu", phase.generation, target_index);
                    putchar('\n');
                    if (r) {
                        rc = 4;
                        break;
                    }
                }
            }
        }
    }
    b.value = original;
    int r = ioctl(c, VIDIOC_S_CTRL, &b);
    printf("PHASE_RESTORE value=%d rc=%d\n", original, r);
    close(c);
    close(s);
    return r ? 5 : rc;
}
