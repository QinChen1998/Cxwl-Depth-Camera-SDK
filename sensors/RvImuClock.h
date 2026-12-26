#pragma once
/* RV1103 v1.3.3 clock.c, adapted to an inline, namespaced implementation.
MIT License

Copyright (c) 2026 Alert123456

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
*/
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <cfloat>
namespace RvImu {
using std::abs;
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
inline int delta24(uint32_t x, uint32_t y) { return (int)((x - y + 0x800000) & 0xffffff) - 0x800000; }
inline int cmp(const void *a, const void *b) {
    double x = *(const double *)a, y = *(const double *)b;
    return (x > y) - (x < y);
}
inline double med(double *a, int n) {
    qsort(a, n, sizeof(double), cmp);
    return .5 * (a[n / 2] + a[(n - 1) / 2]);
}
inline double offset(ClockFit *c) {
    double z[47];
    for (int i = 0; i < c->n; i++)
        z[i] = .5 * (c->a[i].lo + c->a[i].hi) - c->k * delta24(c->a[i].tick, c->base);
    return med(z, c->n);
}
// Bracket the chip counter using only C-thread I2C timestamps, never camera time.
inline int fit(ClockFit *c) {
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
inline int project(const ClockFit *c, unsigned tick, uint64_t *ns, uint64_t *lo, uint64_t *hi) {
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

} // namespace RvImu
