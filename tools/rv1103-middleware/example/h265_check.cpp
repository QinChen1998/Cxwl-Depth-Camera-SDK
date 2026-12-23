#include "h265_reader.hpp"
#include <fstream>
#include <iostream>
#include <map>
#include <sstream>
#include <string>

using namespace std;
using u64 = uint64_t;

// Exact board PTS only. Packet arrival, VENC order and RGB frame numbers
// cannot be used to replace a missing picture.
static int audit() {
    ifstream frames("triplets.csv"), video("h265.csv");
    string line;
    if (!getline(frames, line) || line.find("seq,rgb_id,frame,rgb_ns,") != 0 ||
        !getline(video, line) || line != "sequence,rgb_ns,bytes")
        throw runtime_error("invalid CSV header");
    map<u64, unsigned> pts;
    u64 prior_pts = 0;
    while (getline(video, line)) {
        istringstream row(line);
        u64 seq, ns, bytes;
        char a, b;
        if (!(row >> seq >> a >> ns >> b >> bytes) || a != ',' || b != ',' || !bytes ||
            ns <= prior_pts || seq > UINT32_MAX || !pts.emplace(ns, static_cast<unsigned>(seq)).second)
            throw runtime_error("invalid, duplicate or reversed H265 timestamp");
        prior_pts = ns;
    }
    unsigned rows = 0, match = 0, stable = 0, good = 0, live = 0, paired = 0;
    unsigned prev_id = 0, start_gaps = 0, steady_gaps = 0, wrong_id = 0;
    prior_pts = 0;
    while (getline(frames, line)) {
        istringstream row(line);
        string field;
        u64 rgb = 0, sof0 = 0, delivered = 0;
        unsigned rgb_id = 0;
        for (int k = 0; k <= 19; ++k) {
            if (!getline(row, field, ','))
                throw runtime_error("truncated TRI1 row");
            if (k == 1) rgb_id = stoul(field);
            if (k == 3) rgb = stoull(field);
            if (k == 12) delivered = stoull(field);
            if (k == 19) sof0 = stoull(field);
        }
        if (!sof0 || rgb <= prior_pts) throw runtime_error("invalid TRI1 time base or order");
        const bool steady = rgb >= sof0 + 30000000000ULL;
        if (rows && rgb_id != prev_id + 1) {
            if (steady) ++steady_gaps;
            else ++start_gaps;
        }
        ++rows;
        prev_id = rgb_id;
        prior_pts = rgb;
        const auto it = pts.find(rgb);
        const bool same = it != pts.end();
        if (same && it->second != rgb_id) ++wrong_id;
        match += same;
        if (delivered) { ++live; paired += same; }
        if (steady) { ++stable; good += same; }
    }
    cout << "H265_PTS exact=" << match << "/" << rows << " video=" << pts.size()
         << " released=" << paired << "/" << live << " steady=" << good << "/" << stable
         << " id_mismatch=" << wrong_id << " source_gaps_boot=" << start_gaps
         << " source_gaps_steady=" << steady_gaps << endl;
    return rows && !wrong_id && !steady_gaps && good == stable && paired == live &&
           match == rows && pts.size() == rows ? 0 : 1;
}

int main(int argc, char **argv) {
    try {
        if (argc == 2 && string(argv[1]) == "--audit")
            return audit();
        if (argc < 3 || argc > 4 || (argc == 4 && string(argv[3]) != "--save"))
            throw runtime_error("h265_check.exe PORT EXPECTED [--save] or --audit");
        const auto port = stoul(argv[1]), expected = stoul(argv[2]);
        if (!port || port > 65535 || !expected || expected > 400000)
            throw runtime_error("invalid port or frame count");
        ofstream index("h265.csv"), save;
        if (argc == 4) save.open("rgb.hevc", ios::binary);
        if (!index || !save) throw runtime_error("cannot open H265 output");
        index << "sequence,rgb_ns,bytes\n";
        tri::HevcReader video(static_cast<uint16_t>(port));
        unsigned count = 0, gaps = 0, prev = 0;
        u64 first = 0, last = 0, bytes = 0;
        while (video.next()) {
            const auto &h = video.header;
            if (!count) first = h.rgb_ns;
            if (count && (h.sequence != prev + 1 || h.rgb_ns <= last)) ++gaps;
            prev = h.sequence;
            last = h.rgb_ns;
            bytes += h.payload_bytes;
            index << h.sequence << ',' << h.rgb_ns << ',' << h.payload_bytes << '\n';
            if (save.is_open())
                save.write(reinterpret_cast<const char *>(video.annex_b.data()), h.payload_bytes);
            if (++count % 450 == 0) {
                index.flush();
                cout << "H265 progress=" << count << " gaps=" << gaps << endl;
            }
            if (!index || !save) throw runtime_error("H265 output failed");
        }
        if (save.is_open()) save.close();
        index.close();
        cout << "H265 frames=" << count << " gaps=" << gaps << " bytes=" << bytes
             << " hz=" << (last > first ? (count - 1) * 1e9 / (last - first) : 0) << endl;
        if (count != expected || !index || !save) return 1;
        // A VI sequence jump may already be present in TRI1. Require the independent audit.
        return gaps ? 3 : 0;
    } catch (const exception &e) {
        cerr << e.what() << endl;
        return 2;
    }
}
