#ifndef TMF8829_WARNING_POLICY_H
#define TMF8829_WARNING_POLICY_H
#include <stdlib.h>
#include <string.h>
static inline int tmf8829_observe08(void) {
#ifdef TMF8829_DIAG08
    const char *p = getenv("CANONICAL_WARNING_POLICY");
    return p && strcmp(p, "observe-0x08") == 0;
#else
    return 0;
#endif
}
static inline int tmf8829_warning_fatal(unsigned warnings) {
    const char *policy = getenv("CANONICAL_WARNING_POLICY");
    if (!policy || strcmp(policy, "observe-all") == 0) return 0;
    unsigned ignored = tmf8829_observe08() ? 8u : 0u;
    if (policy && strcmp(policy, "observe-0x10") == 0) ignored = 16u;
    return (warnings & ~ignored) != 0;
}
#endif
