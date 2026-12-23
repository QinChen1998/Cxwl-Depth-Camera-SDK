/* Single-session IMU reader for imu_stream.sh. The wrapper owns the port,
 * mux, pull-ups and exclusive lock. This process owns the sensor registers.
 * FIFO words: Gx Gy Gz Ax Ay Az, signed little endian. No decimation. */
#define _GNU_SOURCE
#include <errno.h>
#include <linux/gpio.h>
#include "tri.h"
#include <fcntl.h>
#include <poll.h>
#include <linux/i2c.h>
#include <linux/i2c-dev.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

#define BATCH 24
#define WARM_MAX 96
#define LEASE_US 8000000ULL
static uint16_t addr;
#define FIFO_CTRL3 0x08
#define FIFO_CTRL5 0x0a
#define CTRL1_XL 0x10
#define CTRL2_G 0x11
#define CTRL3_C 0x12
#define STATUS1 0x3a
#define DATA_L 0x3e

static int fd = -1, changed = 0;
static volatile sig_atomic_t stop = 0;
static uint8_t original_ctrl[] = {0, 0, 4, 0, 0, 0, 0, 0, 0xe0, 0};
static const uint8_t original_fifo[] = {0, 0, 0, 0, 0};
static uint8_t run_ctrl[] = {0x80, 0x80, 0x44, 0, 0, 0, 0, 0, 0xe0, 0x20};
static const uint8_t run_fifo[] = {0, 0x80, 0x09, 0x08, 0x46};
typedef unsigned long long us_t;

static us_t now(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t)) {
        stop = 1;
        return 0;
    }
    return (us_t)t.tv_sec * 1000000ULL + (unsigned)t.tv_nsec / 1000;
}
static void request_stop(int sig) { stop = sig; }
static void nap(unsigned us) {
    struct timespec t = {0, (long)us * 1000};
    while (!stop && nanosleep(&t, &t) < 0 && errno == EINTR) {
    }
}
static int transact(struct i2c_msg *msg, unsigned count, int reg) {
    struct i2c_rdwr_ioctl_data transfer = {.msgs = msg, .nmsgs = count};
    int r = ioctl(fd, I2C_RDWR, &transfer);
    if (r != (int)count) {
        int e = r < 0 ? errno : 0;
        printf("IMU ERROR IIC3 reg=0x%02x n=%u result=%d errno=%d t=%llu\n", reg, msg[count - 1].len, r, e,
               now());
        return -1;
    }
    return 0;
}
static int readreg(uint8_t reg, uint8_t *buf, unsigned len) {
    struct i2c_msg msg[2] = {{.addr = addr, .flags = 0, .len = 1, .buf = &reg},
                             {.addr = addr, .flags = I2C_M_RD, .len = len, .buf = buf}};
    return transact(msg, 2, reg);
}
static int setreg(uint8_t reg, uint8_t val) {
    uint8_t pair[2] = {reg, val}, actual;
    struct i2c_msg msg = {.addr = addr, .flags = 0, .len = 2, .buf = pair};
    if (transact(&msg, 1, reg) || readreg(reg, &actual, 1))
        return -1;
    if (val != actual) {
        printf("IMU ERROR VERIFY reg=0x%02x expected=%02x got=%02x\n", reg, val, actual);
        return -1;
    }
    return 0;
}
static int verify(int running) {
    uint8_t id, resolution, pulse, ctrl[10], fifo[5], ints[2];
    if (readreg(0x5c, &resolution, 1) || readreg(0x0b, &pulse, 1) || readreg(0x0f, &id, 1) ||
        readreg(0x10, ctrl, 10) || readreg(0x06, fifo, 5) || readreg(0x0d, ints, 2))
        return -1;
    /* Upper bits of CTRL9_XL depend on the silicon revision. Preserve them. */
    if (!changed && !running)
        original_ctrl[8] = run_ctrl[8] = ctrl[8] & 0xe0;
    if (id != 0x6a || resolution != (running ? 0x10 : 0) || pulse != (running ? 0x80 : 0) ||
        ints[0] != (running ? 2 : 0) || ints[1] != 0 ||
        memcmp(ctrl, running ? run_ctrl : original_ctrl, 10) ||
        memcmp(fifo, running ? run_fifo : original_fifo, 5)) {
        puts("IMU ERROR IMU control/FIFO state changed");
        return -1;
    }
    return 0;
}
static int restore(void) {
    alarm(0);
    if (!changed)
        return 0;
    for (int n = 0; n < 3; n++) {
        int bad = setreg(0x0d, 0);
        bad |= setreg(0x0b, 0);
        bad |= setreg(FIFO_CTRL5, 0);
        bad |= setreg(0x07, 0);
        bad |= setreg(0x09, 0);
        bad |= setreg(FIFO_CTRL3, 0);
        bad |= setreg(0x19, 0);
        bad |= setreg(0x5c, 0);
        bad |= setreg(CTRL2_G, 0);
        bad |= setreg(CTRL1_XL, 0);
        bad |= setreg(CTRL3_C, 0x04);
        if (!bad && !verify(0)) {
            changed = 0;
            return 0;
        }
        nap(15000);
    }
    puts("IMU ERROR sensor restore failed");
    return -1;
}
struct state {
    int words, pat, flags;
    us_t t, lo, hi;
};
static int status(struct state *s) {
    uint8_t b[4];
    us_t start = now();
    if (readreg(STATUS1, b, 4))
        return -1;
    s->lo = start;
    s->hi = now();
    s->t = (start + s->hi) / 2;
    s->words = b[0] + ((b[1] & 7) << 8);
    s->flags = b[1] & 0xf0;
    s->pat = b[2] + ((b[3] & 3) << 8);
    if ((s->flags & 0x60) || s->pat) {
        printf("IMU ERROR FIFO t=%llu words=%d pattern=%d flags=0x%02x\n", s->t, s->words, s->pat, s->flags);
        return 1;
    }
    return 0;
}
static uint8_t buf[18 * WARM_MAX];
static int start_imu(void) {
    if (verify(0) || verify(0) || stop)
        return -1;
    changed = 1;
    /* BDU, IF_INC. Both sensors high performance, +/-2g and +/-250dps.
     * Full-resolution gyro + XL only. No decimation. Pulsed gyro DRDY on INT1. */
    if (setreg(CTRL3_C, 0x44) || setreg(CTRL1_XL, 0x80) || setreg(CTRL2_G, 0x80) || setreg(0x5c, 0x10) ||
        setreg(0x19, 0x20) || setreg(FIFO_CTRL3, 9) || setreg(0x09, 0x08) || setreg(0x07, 0x80))
        return -1;
    nap(350000);
    if (stop || setreg(0x0b, 0x80) || setreg(0x0d, 2) || setreg(FIFO_CTRL5, 0x46))
        return -1;
    nap(12000);
    if (verify(1))
        return -1;
    /* Discard first complete sets and any startup transient. */
    struct state s;
    if (status(&s) || s.words < 9 || s.words >= WARM_MAX * 9)
        return -1;
    if (readreg(DATA_L, buf, 18 * (s.words / 9)))
        return -1;
    return 0;
}
/* Keep acquisition independent from SSH round-trip time. Renew at 1 Hz.
 * A partial command never blocks I2C. EOF, timeout or a broken pipe unwind. */
static int control(us_t t) {
    static us_t lease, next;
    static char line[5];
    static size_t n;
    if (!lease) {
        lease = t;
        next = t + 1000000;
    }
    struct pollfd in = {.fd = STDIN_FILENO, .events = POLLIN};
    int r = poll(&in, 1, 0);
    if (r < 0 && errno != EINTR)
        return -1;
    if (r > 0) {
        char b[64];
        ssize_t size = read(in.fd, b, sizeof b);
        if (size <= 0)
            return -1;
        for (ssize_t i = 0; i < size; i++) {
            if (b[i] == '\r')
                continue;
            if (b[i] == '\n') {
                line[n] = 0;
                if (!strcmp(line, "STOP"))
                    return 1;
                if (strcmp(line, "READ"))
                    return -1;
                n = 0;
                lease = t;
            } else if (n < sizeof(line) - 1)
                line[n++] = b[i];
            else
                return -1;
        }
    }
    if (t - lease >= LEASE_US) {
        puts("IMU ERROR host heartbeat timeout");
        return -1;
    }
    if (t >= next) {
        /* Lease renewed via pipe. */
        next = t + 1000000;
    }
    return 0;
}

/* GPIO42 is GPIO1_B2 on this board. No output or pin mux changes here. */
static int irqfd = -1;
static int claim_input(void) {
    struct gpiochip_info info = {0};
    struct gpio_v2_line_request req = {0};
    int chip = open("/dev/gpiochip1", O_RDONLY | O_CLOEXEC);
    if (chip < 0 || ioctl(chip, GPIO_GET_CHIPINFO_IOCTL, &info) < 0 || strcmp(info.label, "gpio1") ||
        info.lines != 32) {
        printf("IMU ERROR wrong GPIO controller label=%s n=%u errno=%d\n", info.label, info.lines, errno);
        if (chip >= 0)
            close(chip);
        return -1;
    }
    req.num_lines = 1;
    req.offsets[0] = 10;
    req.config.flags = GPIO_V2_LINE_FLAG_INPUT | GPIO_V2_LINE_FLAG_EDGE_RISING;
    req.event_buffer_size = 256;
    strcpy(req.consumer, "imu-drdy-check");
    if (ioctl(chip, GPIO_V2_GET_LINE_IOCTL, &req) < 0) {
        printf("IMU ERROR GPIO42 request failed errno=%d\n", errno);
        close(chip);
        return -1;
    }
    close(chip);
    irqfd = req.fd;
    return fcntl(irqfd, F_SETFL, O_NONBLOCK);
}

// The writer never waits for a network client. Pipe overflow starts a new epoch.
static int measure(int out) {
    Batch batch = {0};
    uint64_t count = 0;
    unsigned recoveries = 0;
    us_t last = now();
    for (;;) {
        int cmd = control(now());
        if (cmd || stop)
            return cmd == 1 ? verify(1) : -1;
        struct state s;
        int rc = status(&s);
        if (rc < 0)
            return -1;
        if (rc > 0) {
            if (++recoveries > 3 || setreg(FIFO_CTRL5, 0) || setreg(FIFO_CTRL5, 0x46) || verify(1))
                return -1;
            batch.epoch++;
            batch.flags |= 1;
            last = now();
            nap(12000);
            continue;
        }
        if (s.t - last > 500000)
            return -1;
        if (s.words < 9 * BATCH) {
            nap((BATCH - s.words / 9) * 550 - 250);
            continue;
        }
        if (readreg(DATA_L, buf, BATCH * 18))
            return -1;
        last = now();
        batch.done = last * 1000;
        batch.words = s.words;
        uint8_t t[3];
        batch.lo = now() * 1000;
        if (readreg(0x40, t, 3))
            return -1;
        batch.hi = (now() + 1) * 1000;
        batch.timer = t[0] | (t[1] << 8) | (t[2] << 16);
        batch.first = count + 1;
        for (int i = 0; i < BATCH; i++) {
            uint8_t *p = buf + i * 18;
            memcpy(batch.samples + i, p, 12);
            batch.samples[i].tick = p[15] | (p[12] << 8) | (p[13] << 16);
        }
        count += BATCH;
        struct gpio_v2_line_event events[128];
        if (read(irqfd, events, sizeof events) < 0 && errno != EAGAIN)
            return -1;
        if (write(out, &batch, sizeof batch) != (ssize_t)sizeof batch) {
            if (errno != EAGAIN)
                return -1;
            if (!(batch.flags & 2))
                batch.epoch++;
            batch.flags |= 2;
        } else
            batch.flags = 0;
        if (count % (BATCH * 720) == 0 && verify(1))
            return -1;
        alarm(9);
    }
}
int main(int argc, char **argv) {
    if (argc != 2 || (strcmp(argv[1], "0x6b") && strcmp(argv[1], "0x6a")))
        return 2;
    addr = strtoul(argv[1], NULL, 0);
    setvbuf(stdout, NULL, _IOLBF, 0);
    struct sigaction sa = {0};
    sa.sa_handler = request_stop;
    sigemptyset(&sa.sa_mask);
    sigaction(SIGTERM, &sa, 0);
    sigaction(SIGINT, &sa, 0);
    sigaction(SIGHUP, &sa, 0);
    sigaction(SIGPIPE, &sa, 0);
    sigaction(SIGALRM, &sa, 0);
    alarm(9);
    int out = open(getenv("TRI_FIFO"), O_WRONLY | O_CLOEXEC);
    if (out < 0 || fcntl(out, F_SETFL, O_NONBLOCK) < 0)
        return 3;
    fd = open("/dev/i2c-3", O_RDWR | O_CLOEXEC);
    if (fd < 0 || ioctl(fd, I2C_SLAVE, addr) < 0)
        return 3;
    int result = claim_input() || start_imu() || measure(out);
    if (restore())
        result = 2;
    if (irqfd >= 0)
        close(irqfd);
    close(fd);
    close(out);
    return result;
}
