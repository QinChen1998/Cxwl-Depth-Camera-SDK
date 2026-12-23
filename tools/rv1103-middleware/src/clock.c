#include "tri.h"
#include <math.h>
#include <stdlib.h>
#include <float.h>
int delta24(uint32_t x, uint32_t y) { return (int)((x - y + 0x800000) & 0xffffff) - 0x800000; }
static int cmp(const void *a, const void *b) {
    double x = *(const double *)a, y = *(const double *)b;
    return (x > y) - (x < y);
}
static double med(double *a, int n) {
    qsort(a, n, sizeof(double), cmp);
    return .5 * (a[n / 2] + a[(n - 1) / 2]);
}
static double offset(ClockFit *c) {
    double z[47];
    for (int i = 0; i < c->n; i++)
        z[i] = .5 * (c->a[i].lo + c->a[i].hi) - c->k * delta24(c->a[i].tick, c->base);
    return med(z, c->n);
}
// Bracket the chip counter using only C-thread I2C timestamps, never camera time.
int fit(ClockFit *c) {
    int n = 0;
    for (int i = 0; i < c->n; i++)
        if (c->a[i].hi > c->a[i].lo && c->a[i].hi - c->a[i].lo <= 420000)
            c->a[n++] = c->a[i];
    if (n < 20)
        return 0;
    c->n = n;
    c->base = c->a[n - 1].tick;
    double k[100];
    int count = 0;
    for (int i = 0; i < 10; i++)
        for (int j = n - 10; j < n; j++) {
            Anchor a = c->a[i], b = c->a[j];
            int dx = delta24(b.tick, a.tick);
            if (dx >= 8000)
                k[count++] = ((double)b.lo + b.hi - a.lo - a.hi) / (2. * dx);
        }
    if (count < 20)
        return 0;
    c->k = med(k, count);
    if (c->k < 21000 || c->k > 29000)
        return 0;
    c->b = offset(c);
    int good = 0;
    for (int i = 0; i < n; i++) {
        Anchor a = c->a[i];
        double t = c->b + c->k * delta24(a.tick, c->base);
        if (t >= a.lo - 30000. && t <= a.hi + 30000.)
            c->a[good++] = a;
    }
    if (good * 10 < n * 9 || good < 18)
        return 0;
    c->n = good;
    c->kmin = 21000;
    c->kmax = 29000;
    count = 0;
    for (int i = 0; i < 8; i++)
        for (int j = good - 8; j < good; j++) {
            Anchor a = c->a[i], b = c->a[j];
            int dx = delta24(b.tick, a.tick);
            if (dx <= 6000)
                continue;
            c->kmin = fmax(c->kmin, ((double)b.lo - a.hi) / (dx + 1));
            c->kmax = fmin(c->kmax, ((double)b.hi - a.lo) / (dx - 1));
            count++;
        }
    if (count < 8 || c->kmin > c->kmax)
        return 0;
    c->k = fmin(c->kmax, fmax(c->kmin, c->k));
    c->b = offset(c);
    return 1;
}
int project(const ClockFit *c, unsigned tick, uint64_t *ns, uint64_t *lo, uint64_t *hi) {
    int x = delta24(tick, c->base);
    if (abs(x) > 120000)
        return 0;
    double a = 0, b = DBL_MAX;
    for (int i = 0; i < c->n; i++) {
        Anchor q = c->a[i];
        int dx = x - delta24(q.tick, c->base);
        a = fmax(a, q.lo + (dx - 1) * (dx > 1 ? c->kmin : c->kmax));
        b = fmin(b, q.hi + (dx + 1) * (dx >= -1 ? c->kmax : c->kmin));
    }
    if (a > b)
        return 0;
    *lo = (uint64_t)floor(a);
    *hi = (uint64_t)ceil(b);
    *ns = (uint64_t)round(fmin(b, fmax(a, c->b + c->k * x)));
    return 1;
}
