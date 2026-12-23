#pragma once
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <stdexcept>
#include <string>
constexpr int NX = 144, NY = 81, N = NX * NY;
struct Tile {
    float delta, mean, range, clip;
};
inline std::string tilePath(const char *phase, int index) {
    return std::string(std::getenv("TRI_LSC_DIR")) + "/" + phase + std::to_string(index) + ".tiles";
}
// Rockchip compact BGGR10. Hann endpoints have weight zero, so diagonal
// neighbours are always inside this same 16 x 16 tile.
inline void summarize(const unsigned char *data, const char *phase, int index) {
    static Tile result[N];
    double h[8] = {};
    for (int i = 1; i < 7; i++)
        h[i] = (1 - std::cos(i * 6.283185307179586 / 7)) / 7;
    for (int y = 0; y < NY; y++)
        for (int x = 0; x < NX; x++) {
            int r[256], clipped = 0;
            for (int j = 0; j < 16; j++) {
                auto row = data + 3072 * (16 * y + j) + 20 * x;
                for (int i = 0; i < 16; i++) {
                    auto p = row + i * 10 / 8;
                    int v = ((p[0] + 256 * p[1]) >> ((i * 10) % 8)) & 1023;
                    r[j * 16 + i] = v;
                    clipped += v >= 1020;
                }
            }
            auto error = [&](int i) { return r[i] - .25 * (r[i - 17] + r[i - 15] + r[i + 15] + r[i + 17]); };
            float cell[64], sum = 0;
            double d = 0;
            for (int j = 0; j < 8; j++)
                for (int i = 0; i < 8; i++) {
                    int k = j * 32 + i * 2;
                    sum += (cell[8 * j + i] = .5f * (r[k + 1] + r[k + 16]));
                    if (h[i] * h[j] > 0)
                        d += h[i] * h[j] * .5 * (error(k + 1) - error(k + 16));
                }
            std::sort(cell, cell + 64);
            result[y * NX + x] = {float(d), sum / 64,
                                  .85f * (cell[60] - cell[3]) + .15f * (cell[59] - cell[4]), clipped / 256.f};
        }
    auto fp = std::fopen(tilePath(phase, index).c_str(), "wb");
    if (!fp)
        throw std::runtime_error("tile open");
    bool ok = std::fwrite(result, sizeof result, 1, fp) == 1;
    if (std::fclose(fp) || !ok)
        throw std::runtime_error("tile write");
}
