// SC3336 2304x1296 six-exposure dual-green response fit.
// Operates on small summaries. The caller pins the exact factory IQ by SHA-256.
#include "tiles.hpp"
#include <fstream>
#include <vector>
#include <utility>
#include <iterator>
using namespace std;

static Tile levels[6][N], frames[6][N];
struct Point {
    double x, y, z;
};
struct Node {
    double estimate, confidence;
};
static Node mesh[289];

static double median(double *p, int n) {
    if (n <= 0)
        throw runtime_error("empty median");
    sort(p, p + n);
    return .5 * (p[n / 2] + p[(n - 1) / 2]);
}
static void load(int level, const char *phase, bool repeat = false) {
    int n = repeat ? 6 : 3;
    for (int i = 0; i < n; i++) {
        auto file = tilePath(i < 3 ? phase : "e160_repeat", i % 3);
        ifstream input(file, ios::binary);
        if (!input.read(reinterpret_cast<char *>(frames[i]), sizeof frames[i]) || input.peek() != EOF)
            throw runtime_error("missing or incomplete tiles");
        input.close();
        if (remove(file.c_str()))
            throw runtime_error("tile cleanup");
    }
    for (int i = 0; i < N; i++) {
        auto m = [&](float Tile::*key) {
            double v[6];
            for (int j = 0; j < n; j++) {
                v[j] = frames[j][i].*key;
                if (!isfinite(v[j]))
                    throw runtime_error("tile value");
            }
            return float(median(v, n));
        };
        levels[level][i] = {m(&Tile::delta), m(&Tile::mean), m(&Tile::range), m(&Tile::clip)};
    }
}
static bool valid(Tile t) {
    return t.clip == 0 && t.mean < 940 && t.range <= max(14., .32 * (t.mean - 64) + 4);
}
static double limit(double x) { return min(1., max(0., x)); }
static bool fit() {
    vector<Point> train, test;
    for (int i = 0; i < N; i++) {
        double v[15];
        int n = 0;
        for (int j = 0; j < 6; j++)
            for (int k = j + 1; k < 6; k++) {
                Tile a = levels[j][i], b = levels[k][i];
                double x = b.mean - a.mean, y = a.delta - b.delta;
                if (valid(a) && valid(b) && x >= 28 && abs(y) < .42 * x)
                    v[n++] = log((x + .5 * y) / (x - .5 * y));
            }
        if (n < 2)
            continue;
        double z = median(v, n);
        for (int k = 0; k < n; k++)
            v[k] = abs(v[k] - z);
        if (median(v, n) > .035)
            continue;
        int x = i % NX, y = i / NX;
        ((x + y) % 2 ? test : train).push_back({(x + .5) * 16 / NX, (y + .5) * 16 / NY, z});
    }
    int supported = 0;
    for (int i = 0; i < 289; i++) {
        vector<pair<double, double>> neighbors;
        double sum = 0, nearest = 10;
        for (auto p : train) {
            double x = p.x - i % 17, y = p.y - i / 17, d = x * x + y * y;
            if (d >= 6.25)
                continue;
            double w = exp(-.5 * d / (.68 * .68));
            sum += w;
            nearest = min(nearest, d);
            neighbors.emplace_back(p.z, w);
        }
        sort(neighbors.begin(), neighbors.end());
        double accum = 0;
        for (auto p : neighbors) {
            accum += p.second;
            if (accum >= sum * .5) {
                mesh[i] = {max(-.28, min(.28, p.first)),
                           limit(sum / 12) * limit((1.9 - sqrt(nearest)) / .85)};
                supported += mesh[i].confidence > .99;
                break;
            }
        }
    }
    vector<double> before, after;
    auto grid = [](int i) { return mesh[i].confidence * mesh[i].estimate; };
    for (auto p : test) {
        int i = int(p.y) * 17 + int(p.x);
        double x = p.x - int(p.x), y = p.y - int(p.y);
        double pred =
            (1 - y) * ((1 - x) * grid(i) + x * grid(i + 1)) + y * ((1 - x) * grid(i + 17) + x * grid(i + 18));
        before.push_back(abs(p.z));
        after.push_back(abs(p.z - pred));
    }
    double a = test.empty() ? 0 : median(before.data(), int(before.size()));
    double b = test.empty() ? 0 : median(after.data(), int(after.size()));
    printf("IQ_FIT train=%zu holdout=%zu supported=%d/289 before=%.8f after=%.8f\n", train.size(),
           test.size(), supported, a, b);
    return supported >= 145 && test.size() >= 100 && a > 0 && b <= a * .8;
}

// Only the 14 pairs of uCoeff arrays are mutable. Matching the entire remainder
// (ignoring JSON formatting whitespace) preserves any previous known correction
// and rejects unexpected scene changes. Always compute from the factory values.
struct Array {
    size_t start, end;
    int v[289];
    string render() const {
        string out;
        for (int i = 0; i < 289; i++) {
            if (v[i] < 1 || v[i] > 4095)
                throw runtime_error("gain out of range");
            if (i)
                out += ',';
            out += to_string(v[i]);
        }
        return out;
    }
};
static string compact(const string &path) {
    ifstream f(path, ios::binary);
    string out;
    bool quoted = false, escape = false;
    for (char c; f.get(c);) {
        if (!quoted && (c == ' ' || c == '\n' || c == '\r' || c == '\t'))
            continue;
        out += c;
        if (!escape && c == '"')
            quoted = !quoted;
        escape = !escape && c == '\\';
        if (out.size() > 600000)
            throw runtime_error("IQ too large");
    }
    if (!f.eof() || out.empty())
        throw runtime_error("IQ read");
    return out;
}
static vector<Array> parse(string &text) {
    vector<Array> tables;
    size_t pos = 0;
    for (int k = 0; k < 28; k++) {
        string key = string("\"lsc_samples_green") + (k % 2 ? "B" : "R") + "\":{\"uCoeff\":[";
        pos = text.find(key, pos);
        if (pos == string::npos)
            throw runtime_error("unexpected IQ table");
        Array a{};
        a.start = pos += key.size();
        for (int i = 0; i < 289; i++) {
            char *end = nullptr;
            long value = strtol(text.c_str() + pos, &end, 10);
            if (value < 1 || value > 4095 || *end != (i == 288 ? ']' : ','))
                throw runtime_error("IQ coefficients");
            a.v[i] = int(value);
            pos = end - text.c_str() + 1;
        }
        a.end = pos - 1;
        tables.push_back(a);
    }
    for (auto it = tables.rbegin(); it != tables.rend(); it++)
        text.erase(it->start, it->end - it->start);
    return tables;
}
static void apply(const char *factory, const char *current, const char *output) {
    string body = compact(factory), live = compact(current), out = body;
    auto arrays = parse(body);
    parse(live);
    if (body != live)
        throw runtime_error("IQ changed outside green tables");
    for (int k = 0; k < 28; k += 2)
        for (int i = 0; i < 289; i++) {
            int &r = arrays[k].v[i], &b = arrays[k + 1].v[i];
            double w = mesh[i].confidence;
            double ratio = (1 - w) * log(double(r) / b) - w * mesh[i].estimate;
            double mid = sqrt(double(r) * b), gr = mid * exp(.5 * ratio), gb = mid * exp(-.5 * ratio);
            double lift = max(1., 1024 / min(gr, gb));
            r = int(nearbyint(gr * lift));
            b = int(nearbyint(gb * lift));
        }
    for (auto it = arrays.rbegin(); it != arrays.rend(); it++)
        out.replace(it->start, it->end - it->start, it->render());
    ofstream dest(output, ios::binary);
    dest << out;
    dest.close();
    if (!dest)
        throw runtime_error("candidate write");
}
int main(int argc, char **argv) {
    if (argc != 4 || !getenv("TRI_LSC_DIR"))
        return 2;
    try {
        const char *names[] = {"d4", "e48", "e160", "e480", "e960", "e1280"};
        for (int i = 0; i < 6; i++)
            load(i, names[i], i == 2);
        if (!fit())
            return 3;
        apply(argv[1], argv[2], argv[3]);
        return 0;
    } catch (const exception &e) {
        fprintf(stderr, "IQ_ERROR %s\n", e.what());
        return 1;
    }
}
