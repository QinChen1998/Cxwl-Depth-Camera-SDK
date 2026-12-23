// Independent host-side rate check. Use the delivered clock model unchanged.
// Report samples whose entire projected time range is inside (done-1s,done].
#include "src/tri.h"
#include <algorithm>
#include <charconv>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <fstream>
#include <iostream>
#include <stdexcept>

int main(int argc, char **argv) {
    try {
        uint64_t start=0, end=0;
        auto number=[](const char *s, uint64_t &v) {
            const char *last=s+strlen(s);
            auto rc=std::from_chars(s,last,v);
            return rc.ec==std::errc{} && rc.ptr==last;
        };
        if(argc!=3 || !number(argv[1],start) || !number(argv[2],end) || start>=end)
            throw std::runtime_error("imu_windows start_ns end_ns");
        std::ifstream input("imu.bin",std::ios::binary);
        std::deque<Batch> batches;
        std::deque<Anchor> times;
        Batch next{};
        unsigned windows=0, min_hz=~0u, below=0, invalid=0, no_fit=0;
        uint64_t worst=0, first=0;
        while(input.read(reinterpret_cast<char*>(&next),sizeof next)){
            if(next.flags || next.words>=2048 || next.lo>=next.hi || next.done>next.lo ||
                (!batches.empty() && (next.epoch!=batches.back().epoch ||
                 next.first!=batches.back().first+24 || next.done<=batches.back().done)))
                throw std::runtime_error("invalid FIFO sequence");
            batches.push_back(next);
            if(batches.size()<48) continue;
            ClockFit c{};
            for(int i=0;i<47;++i) {
                const auto& b=batches[i];
                c.a[c.n++]={b.lo,b.hi,b.timer};
            }
            const auto &b=batches[46];
            if(!first) first=b.done;
            if(fit(&c)) {
                for(int i=0;i<24;i++) {
                    const unsigned tick=b.samples[i].tick;
                    int good=0;
                    for(int j:{-2,-1,1,2}) {
                        const int pos=46*24+i+j;
                        unsigned near_tick=batches[pos/24].samples[pos%24].tick;
                        good+=std::abs(delta24(near_tick,tick)-24*j)<=3;
                    }
                    uint64_t time,lo,hi;
                    if(good>=3 && project(&c,tick,&time,&lo,&hi))
                        times.push_back({lo,hi,tick});
                    else ++invalid;
                }
            } else ++no_fit;
            // FIFO delivery lags the physical sample tags. Evaluate a completed
            // earlier window with later raw batches available as look-ahead.
            // Counting only up to this batch would measure USB/FIFO latency.
            const auto t=batches[32].done;
            while(!times.empty() && times.front().lo+1000000000ULL<=t) times.pop_front();
            if(t>=std::max(start,first)+1000000000ULL && t<=end) {
                unsigned n=0;
                for(const auto &a:times) n+=a.lo+1000000000ULL>t && a.hi<=t;
                if(n<min_hz) {min_hz=n;worst=t;}
                below+=n<1704;
                ++windows;
            }
            batches.pop_front();
        }
        if(!input.eof() || input.gcount()) throw std::runtime_error("partial FIFO capture");
        std::cout<<"{\"windows\":"<<windows<<",\"min_hz\":"<<(windows?min_hz:0)
                 <<",\"below_1704\":"<<below<<",\"worst_end_ns\":"<<worst
                 <<",\"excluded_tags\":"<<invalid<<",\"unfit_batches\":"<<no_fit<<"}\n";
        return 0;
    } catch(const std::exception& e) {
        std::cerr<<e.what()<<'\n';
        return 1;
    }
}
