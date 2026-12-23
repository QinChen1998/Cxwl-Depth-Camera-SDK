/* Included by sync_driver_main.c after the shared driver's stop handling. */
#include <ctype.h>
#include <errno.h>
#include <sys/stat.h>
#include "tmf8829_sync_private.h"

static unsigned schedule_generation;
static int schedule_started;
static const unsigned long long max_schedule_wait_ns = 60000000000ULL;

struct schedule_request {
    unsigned long long target_ns;
    unsigned long long target_index;
};

static int parse_schedule(const char *line, struct schedule_request *request)
{
    char *end;
    if (!isdigit((unsigned char)*line))
        return -1;
    errno = 0;
    request->target_ns = strtoull(line, &end, 10);
    if (errno || !isspace((unsigned char)*end))
        return -1;
    while (isspace((unsigned char)*end))
        end++;
    if (!isdigit((unsigned char)*end))
        return -1;
    errno = 0;
    request->target_index = strtoull(end, &end, 10);
    while (isspace((unsigned char)*end))
        end++;
    return errno || *end ? -1 : 0;
}

/* The single controller publishes by rename, then waits for the START result. */
static int take_schedule(struct schedule_request *request)
{
    char line[128];
    int fd = open(schedule_path, O_RDONLY | O_CLOEXEC | O_NONBLOCK | O_NOFOLLOW);
    if (fd < 0) {
        if (errno == ENOENT)
            return 0;
        perror("TOF_SCHED_OPEN");
        return -1;
    }
    struct stat st;
    ssize_t length = -1;
    if (fstat(fd, &st) == 0 && S_ISREG(st.st_mode) &&
        st.st_size > 0 && st.st_size < (off_t)sizeof(line))
        length = read(fd, line, (size_t)st.st_size);
    close(fd);
    if (unlink(schedule_path) < 0) {
        perror("TOF_SCHED_UNLINK");
        return -1;
    }
    if (length <= 0 || length != st.st_size || memchr(line, '\0', (size_t)length)) {
        fprintf(stderr, "TOF_SCHED_REJECT reason=request_size_or_type\n");
        return 0;
    }
    line[length] = '\0';
    if (parse_schedule(line, request)) {
        fprintf(stderr, "TOF_SCHED_REJECT reason=request_format\n");
        return 0;
    }
    unsigned long long now = irq_now();
    if (request->target_ns < now + 30000000ULL ||
        request->target_ns > now + max_schedule_wait_ns) {
        fprintf(stderr, "TOF_SCHED_REJECT reason=target_range target_ns=%llu now_ns=%llu\n",
                request->target_ns, now);
        return 0;
    }
    return 1;
}

static int wait_for_schedule(unsigned long long target_ns)
{
    while (!g_stop_requested) {
        unsigned long long now = irq_now();
        if (now >= target_ns)
            return 0;
        /* Bound shutdown latency if another thread receives the stop signal.
         * The last sleep still uses the exact absolute target. */
        unsigned long long wake_ns = target_ns;
        if (wake_ns - now > 100000000ULL)
            wake_ns = now + 100000000ULL;
        struct timespec deadline = {
            .tv_sec = wake_ns / 1000000000ULL,
            .tv_nsec = wake_ns % 1000000000ULL,
        };
        int rc = clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &deadline, NULL);
        if (rc && rc != EINTR) {
            fprintf(stderr, "TOF_SCHED_SLEEP_ERROR rc=%d\n", rc);
            break;
        }
    }
    return -1;
}

static int clear_pending_results(tmf8829Driver *driver)
{
    uint8_t status;
    int rc = tmf8829ClearPendingInterruptsChecked(driver, &status);
    if (rc) {
        fprintf(stderr, "TOF_SCHED_DRAIN_ERROR generation=%u int_status_rc=%d\n",
                schedule_generation, rc);
        return -1;
    }
    int events = 0;
    for (; events < 64; events++) {
        struct gpioevent_data event;
        struct pollfd p = {irq_fd, POLLIN, 0};
        rc = poll(&p, 1, 0);
        if (rc == 0)
            break;
        if (rc < 0 || !(p.revents & POLLIN) ||
            read(irq_fd, &event, sizeof(event)) != sizeof(event))
            return -1;
    }
    fprintf(stderr, "TOF_SCHED_DRAIN generation=%u int_status=0x%02x queued_edges=%d\n",
            schedule_generation, status, events);
    return events == 64 ? -1 : 0;
}

static int reset_result_parser(tmf8829FrameParser_t *parser)
{
    tmf8829FrameReadyCallback_t callback = parser->frameReadyCallback;
    void *callback_data = parser->frameReadyUserData;
    unsigned char fov = parser->fovCorrection;
    int console = parser->consoleOutputEnabled;
    int dual_mode = parser->dualMode;
    tmf8829FrameParserCleanup(parser);
    tmf8829FrameParserInit(parser);
    parser->frameReadyCallback = callback;
    parser->frameReadyUserData = callback_data;
    parser->fovCorrection = fov;
    parser->consoleOutputEnabled = console;
    parser->dualMode = dual_mode;
    return parser->resultBuffer ? 0 : -1;
}

static int perform_scheduled_start(tmf8829_chip *chip,
                                   const struct schedule_request *request)
{
    tmf8829Driver *driver = &chip->tof_core;
    ++schedule_generation;
    fprintf(stderr, "TOF_SCHED_ARM generation=%u target_index=%llu target_ns=%llu arm_ns=%llu\n",
            schedule_generation, request->target_index, request->target_ns, irq_now());
    if (schedule_started) {
        unsigned long long before = irq_now();
        int rc = tmf8829StopMeasurementChecked(driver);
        fprintf(stderr, "TOF_SCHED_STOP generation=%u before_ns=%llu after_ns=%llu rc=%d\n",
                schedule_generation, before, irq_now(), rc);
        if (rc || reset_result_parser(&chip->frameParser))
            return -1;
        schedule_started = 0;
    }
    if (clear_pending_results(driver))
        return -1;
    unsigned long long now = irq_now();
    if (now >= request->target_ns) {
        fprintf(stderr, "TOF_SCHED_MISSED generation=%u target_ns=%llu now_ns=%llu\n",
                schedule_generation, request->target_ns, now);
        return -1;
    }
    if (wait_for_schedule(request->target_ns) || g_stop_requested)
        return -1;

    struct tmf8829_start_timing timing;
    int rc = tmf8829StartMeasurementTimed(driver, &timing);
    fprintf(stderr, "TOF_SCHED_START generation=%u target_index=%llu target_ns=%llu "
                    "spi_before_ns=%llu spi_after_ns=%llu ack_ns=%llu spi_rc=%d rc=%d\n",
            schedule_generation, request->target_index, request->target_ns,
            timing.spi_before_ns, timing.spi_after_ns, irq_now(), timing.spi_rc, rc);
    schedule_started = rc == 0;
    return rc;
}

static int schedule_check_and_read(tmf8829_chip *chip)
{
    struct schedule_request request;
    int found = schedule_path ? take_schedule(&request) : 0;
    if (found < 0 || (found > 0 && perform_scheduled_start(chip, &request))) {
        if (!g_stop_requested) {
            schedule_failed = 1;
            fprintf(stderr, "TOF_SCHED_ERROR generation=%u\n", schedule_generation);
            tmf8829_request_stop();
        }
        return -1;
    }
    if (irq_fd < 0 && !getenv("SYNC_VERIFY_INT")) { usleep(1000); return tmf8829_app_process_irq(chip); }
    return schedule_path && g_stop_requested ? 0 : irq_readout(chip);
}

static int schedule_initial_start(tmf8829_chip *chip)
{
    if (irq_fd < 0) {
        fprintf(stderr, "TOF_SCHED_ERROR reason=irq_not_ready\n");
        return -1;
    }
    unsigned long long now = irq_now();
    unsigned long long expires_ns = now + max_schedule_wait_ns;
    fprintf(stderr, "TOF_SCHED_READY path=%s now_ns=%llu\n", schedule_path, now);
    struct schedule_request request;
    while (!g_stop_requested && irq_now() < expires_ns) {
        int found = take_schedule(&request);
        if (found < 0)
            return -1;
        if (found > 0) {
            int rc = perform_scheduled_start(chip, &request);
            if (rc && !g_stop_requested)
                fprintf(stderr, "TOF_SCHED_ERROR generation=%u\n", schedule_generation);
            return rc;
        }
        const struct timespec delay = {.tv_nsec = 20000000};
        nanosleep(&delay, NULL);
    }
    if (!g_stop_requested)
        fprintf(stderr, "TOF_SCHED_ERROR reason=first_request_timeout\n");
    return -1;
}
