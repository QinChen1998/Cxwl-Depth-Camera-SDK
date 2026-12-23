#ifndef TRI_H
#define TRI_H
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
enum { N_IMU = 24, SCALE = 6, W = 2304 / SCALE, H = 1296 / SCALE, Z = 1536, IMU = 1, FRAME = 2, DIAG = 3, END = 4, PREVIEW = 5 };
#define TRI_MAGIC 0x31495254u
#pragma pack(push, 1)
typedef struct {
    uint32_t magic, kind, bytes, index;
} Header;
typedef struct {
    int16_t gx, gy, gz, ax, ay, az;
    uint32_t tick;
} Raw;
typedef struct {
    uint64_t first, lo, hi, done;
    uint32_t timer, epoch, words, flags;
    Raw samples[N_IMU];
} Batch;
typedef struct {
    uint64_t rgb, center, publish, imu, imu_seq, sof0, sof, span, bound;
    uint32_t rgb_id, seq, frame, epoch, warning, reason, streak, drops;
    Raw axes;
} Meta;
typedef struct {
    Meta m;
    uint8_t nv12[W * H * 3 / 2];
    uint16_t range_q2[Z];
    uint8_t snr[Z];
    uint16_t signal[Z];
    uint8_t mask[Z / 8];
} Image;
#pragma pack(pop)
enum { NO_PHASE = 1, WRONG_FRAME = 2, NO_IMU = 4, EXCEEDS = 8, GAP = 16, LOCKING = 32, BAD_DATA = 64 };
typedef struct {
    uint64_t lo, hi;
    uint32_t tick;
} Anchor;
typedef struct {
    Anchor a[47];
    int n;
    double k, kmin, kmax, b;
    unsigned base;
} ClockFit;
int fit(ClockFit *c);
int project(const ClockFit *c, unsigned tick, uint64_t *ns, uint64_t *lo, uint64_t *hi);
int delta24(uint32_t x, uint32_t y);
#ifdef __cplusplus
}
#endif
#endif
