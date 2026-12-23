#include "../src/lsc/tiles.hpp"
#include <vector>
// Compact RAW10 with a known green ratio or no usable exposure response.
int main(int argc, char **) {
    std::vector<unsigned char> data(1296 * 3072);
    const char *names[] = {"d4", "e48", "e160", "e480", "e960", "e1280", "e160_repeat"};
    for (int k = 0; k < 7; k++) {
        int g = argc > 1 ? 0 : (k == 6 ? 2 : k) * 6;
        std::fill(data.begin(), data.end(), static_cast<unsigned char>(0));
        for (int y = 0; y < 1296; y++)
            for (int x = 0; x < 2304; x++) {
                unsigned v = 64 + g * 20 + g * ((y % 2) - (x % 2));
                unsigned offset = y * 3072 + x * 10 / 8;
                v <<= (x * 10) % 8;
                data[offset] |= v & 255;
                data[offset + 1] |= v >> 8;
            }
        for (int j = 0; j < 3; j++)
            summarize(data.data(), names[k], j);
    }
}
