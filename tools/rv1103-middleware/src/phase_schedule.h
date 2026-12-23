/* Included by the phase controller after its log parsers. */
#include <limits.h>

struct schedule_footer {
    unsigned frame, t0, t1;
    int valid;
};

struct schedule_phase {
    unsigned generation;
    unsigned long long target_index, target_ns, start_ns;
    struct schedule_footer half;
    struct schedule_footer candidate[2];
    struct schedule_footer first[2];
    unsigned sequence;
    int confirmed, announced;
};

static void schedule_footer(struct schedule_phase *phase, unsigned frame, unsigned layout, unsigned t0,
                            unsigned t1) {
    struct schedule_footer current = {frame, t0, t1, 1};
    if (!(layout & 64)) {
        phase->half = current;
        return;
    }
    phase->candidate[0] = phase->half;
    phase->candidate[1] = current;
    phase->candidate[1].valid = phase->half.valid && phase->half.frame + 1 == frame;
    phase->half.valid = 0;
}

static void schedule_confirm_first(struct schedule_phase *phase, const char *line) {
    unsigned frame = val(line, "\"frame_number\":");
    if (phase->confirmed || !phase->candidate[1].valid || phase->candidate[1].frame != frame ||
        !strstr(line, "\"complete\":true") || val(line, "\"rows\":") != 32 || val(line, "\"cols\":") != 48)
        return;
    phase->first[0] = phase->candidate[0];
    phase->first[1] = phase->candidate[1];
    phase->sequence = val(line, "\"sequence\":");
    phase->confirmed = 1;
}

static double schedule_abs_center(const struct schedule_footer *footer, double scale, double intercept) {
    return intercept + scale * (footer->t0 + .6 * (unsigned)(footer->t1 - footer->t0));
}

static void schedule_emit_first(struct schedule_phase *phase, unsigned count, double scale,
                                double intercept) {
    if (!phase->confirmed || phase->announced)
        return;
    /* The first complete frame is reconstructed after enough clock samples
     * arrive. Its estimate is not a live exposure trigger. */
    double a = schedule_abs_center(&phase->first[0], scale, intercept);
    double b = schedule_abs_center(&phase->first[1], scale, intercept);
    if (!(a >= phase->start_ns && b > a)) {
        fprintf(stdout,
                "TOF_SCHED_FIRST_INVALID generation=%u target_index=%llu tof_frame=%u "
                "first_half_center_ns=%.0f second_half_center_ns=%.0f spi_before_ns=%llu\n",
                phase->generation, phase->target_index, phase->first[1].frame, a, b, phase->start_ns);
        phase->announced = -1;
        return;
    }
    printf("TOF_SCHED_FIRST_FRAME generation=%u target_index=%llu tof_frame=%u center_ns=%.0f "
           "target_ns=%llu spi_before_ns=%llu first_half_frame=%u sequence=%u clock_pairs=%u "
           "first_half_center_ns=%.0f second_half_center_ns=%.0f retrospective=1\n",
           phase->generation, phase->target_index, phase->first[1].frame, (a + b) / 2, phase->target_ns,
           phase->start_ns, phase->first[0].frame, phase->sequence, count, a, b);
    phase->announced = 1;
}

static int schedule_slot(const struct schedule_phase *phase, unsigned frame,
                         unsigned long long *target_index) {
    const unsigned distance = frame - phase->first[1].frame;
    if (phase->announced != 1 || distance >= (1U << 31) || distance % 2 ||
        ULLONG_MAX - phase->target_index < distance / 2)
        return -1;
    *target_index = phase->target_index + distance / 2;
    return 0;
}
