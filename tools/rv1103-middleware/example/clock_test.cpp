#include "../src/tri.h"
#include <cassert>
#include <cmath>
#include <iostream>

int main() {
    // A counter wrap and one isolated bad register read inside a 47-batch window.
    constexpr int first = 0xffe000;
    constexpr uint64_t base = 1000000000000ULL;
    constexpr uint64_t period = 23930;
    ClockFit c{};
    c.n = 47;
    for (int i = 0; i < c.n; ++i) {
        auto ns = base + period * i * 585;
        c.a[i] = {ns - 95000, ns + 105000, unsigned(first + 585 * i) & 0xffffff};
    }
    c.a[15].tick += 300;
    assert(delta24(1, 0xffffff) == 2 && delta24(0xfffffe, 2) == -4);
    assert(fit(&c) && c.n == 46);
    uint64_t ns, lo, hi;
    for (int i = 0; i <= 25600; i += 24) {
        auto actual = base + i * period;
        assert(project(&c, unsigned(first + i) & 0xffffff, &ns, &lo, &hi));
        assert(lo <= actual && actual <= hi && lo <= ns && ns <= hi);
        assert(hi - lo < 500000);
    }
    assert(!project(&c, (c.base + 300000) & 0xffffff, &ns, &lo, &hi));
    c.n = 12;
    assert(!fit(&c));
    std::cout << "PASS: wrap, isolated outlier, bounds, stale tag, insufficient history\n";
}
