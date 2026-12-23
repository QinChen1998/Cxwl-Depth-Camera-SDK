/* Single-session IMU reader for imu_stream.sh. The wrapper owns the port,
 * mux, pull-ups and exclusive lock. This process owns the sensor registers.
 * FIFO words: Gx Gy Gz Ax Ay Az, signed little endian. No decimation. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/gpio.h>
#include <poll.h>
#include <linux/i2c.h>
#include <linux/i2c-dev.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

#define BATCH 24
#define WARM_MAX 96
#define LEASE_US 8000000ULL
static uint16_t addr;
#define FIFO_CTRL3 0x08
#define FIFO_CTRL5 0x0a
#define CTRL1_XL 0x10
#define CTRL2_G 0x11
#define CTRL3_C 0x12
#define STATUS1 0x3a
#define DATA_L 0x3e

static int fd=-1, changed=0;
static volatile sig_atomic_t stop=0;
static uint8_t original_ctrl[]={0,0,4,0,0,0,0,0,0xe0,0};
static const uint8_t original_fifo[]={0,0,0,0,0};
static uint8_t run_ctrl[]={0x80,0x80,0x44,0,0,0,0,0,0xe0,0};
static const uint8_t run_fifo[]={0,0,0x09,0,0x46};
typedef unsigned long long us_t;

static us_t now(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC,&t)) { stop=1; return 0; }
    return (us_t)t.tv_sec*1000000ULL+(unsigned)t.tv_nsec/1000;
}
static void request_stop(int sig) { stop=sig; }
static void nap(unsigned us) {
    struct timespec t={0, (long)us*1000};
    while (!stop && nanosleep(&t,&t)<0 && errno==EINTR) {}
}
static int transact(struct i2c_msg *msg, unsigned count, int reg) {
    struct i2c_rdwr_ioctl_data transfer={.msgs=msg,.nmsgs=count};
    int r=ioctl(fd,I2C_RDWR,&transfer);
    if (r!=(int)count) {
        int e=r<0?errno:0;
        printf("IMU ERROR IIC3 reg=0x%02x n=%u result=%d errno=%d t=%llu\n",reg,
                msg[count-1].len,r,e,now());
        return -1;
    }
    return 0;
}
static int readreg(uint8_t reg,uint8_t *buf,unsigned len) {
    struct i2c_msg msg[2]={
        {.addr=addr,.flags=0,.len=1,.buf=&reg},
        {.addr=addr,.flags=I2C_M_RD,.len=len,.buf=buf}
    };
    return transact(msg,2,reg);
}
static int setreg(uint8_t reg,uint8_t val) {
    uint8_t pair[2]={reg,val}, actual;
    struct i2c_msg msg={.addr=addr,.flags=0,.len=2,.buf=pair};
    if (transact(&msg,1,reg) || readreg(reg,&actual,1)) return -1;
    if (val!=actual) {
        printf("IMU ERROR VERIFY reg=0x%02x expected=%02x got=%02x\n",reg,val,actual);
        return -1;
    }
    return 0;
}
static int verify(int running) {
    uint8_t id,ctrl[10],fifo[5],ints[2];
    if (readreg(0x0f,&id,1) || readreg(0x10,ctrl,10) ||
        readreg(0x06,fifo,5) || readreg(0x0d,ints,2)) return -1;
    /* Upper bits of CTRL9_XL depend on the silicon revision. Preserve them. */
    if (!changed && !running) original_ctrl[8]=run_ctrl[8]=ctrl[8]&0xe0;
    if (id!=0x6a || ints[0]!=0 || ints[1]!=0 ||
        memcmp(ctrl,running?run_ctrl:original_ctrl,10) ||
        memcmp(fifo,running?run_fifo:original_fifo,5)) {
        puts("IMU ERROR IMU control/FIFO state changed");
        return -1;
    }
    return 0;
}
static int restore(void) {
    alarm(0);
    if (!changed) return 0;
    for (int n=0;n<3;n++) {
        int bad=setreg(FIFO_CTRL5,0);
        bad|=setreg(FIFO_CTRL3,0);
        bad|=setreg(CTRL2_G,0);
        bad|=setreg(CTRL1_XL,0);
        bad|=setreg(CTRL3_C,0x04);
        if (!bad && !verify(0)) { changed=0; return 0; }
        nap(15000);
    }
    puts("IMU ERROR sensor restore failed");return -1;
}
struct state {
    int words,pat,flags;
    us_t t;
};
static int status(struct state *s) {
    uint8_t b[4];
    us_t start=now();
    if (readreg(STATUS1,b,4)) return -1;
    s->t=(start+now())/2;
    s->words=b[0]+((b[1]&7)<<8);
    s->flags=b[1]&0xf0;
    s->pat=b[2]+((b[3]&3)<<8);
    if ((s->flags&0x60) || s->pat) {
        printf("IMU ERROR FIFO t=%llu words=%d pattern=%d flags=0x%02x\n",
                s->t,s->words,s->pat,s->flags);
        return -1;
    }
    return 0;
}
static uint8_t buf[12*WARM_MAX];
static int start_imu(void) {
    if (verify(0) || verify(0) || stop) return -1;
    changed=1;
    /* BDU, IF_INC. Both sensors high performance, +/-2g and +/-250dps.
     * Full-resolution gyro + XL only. No decimation. No interrupt output. */
    if (setreg(CTRL3_C,0x44)||setreg(CTRL1_XL,0x80)||setreg(CTRL2_G,0x80)||
        setreg(FIFO_CTRL3,9)) return -1;
    nap(350000);
    if (stop || setreg(FIFO_CTRL5,0x46)) return -1;
    nap(12000);
    if (verify(1)) return -1;
    /* Discard first complete sets and any startup transient. */
    struct state s;
    if (status(&s) || s.words<6 || s.words>=WARM_MAX*6) return -1;
    if (readreg(DATA_L,buf,12*(s.words/6))) return -1;
    return 0;
}
/* Keep acquisition independent from SSH round-trip time. Renew at 1 Hz.
 * A partial command never blocks I2C. EOF, timeout or a broken pipe unwind. */
static int control(us_t t) {
    static us_t lease, next;
    static char line[5];
    static size_t n;
    if (!lease) { lease=t; next=t+1000000; }
    struct pollfd in={.fd=STDIN_FILENO,.events=POLLIN};
    int r=poll(&in,1,0);
    if (r<0 && errno!=EINTR) return -1;
    if (r>0) {
        char b[64];
        ssize_t size=read(in.fd,b,sizeof b);
        if (size<=0) return -1;
        for (ssize_t i=0;i<size;i++) {
            if (b[i]=='\r') continue;
            if (b[i]=='\n') {
                line[n]=0;
                if (!strcmp(line,"STOP")) return 1;
                if (strcmp(line,"READ")) return -1;
                n=0;
                lease=t;
            } else if (n<sizeof(line)-1) line[n++]=b[i];
            else return -1;
        }
    }
    if (t-lease>=LEASE_US) {
        puts("IMU ERROR host heartbeat timeout");
        return -1;
    }
    if (t>=next) {
        if (puts("IMU NEXT")<0) return -1;
        next=t+1000000;
    }
    return 0;
}

static uint32_t crc32(const char *p, size_t n) {
    uint32_t v=~0u;
    while (n--) {
        v^=(uint8_t)*p++;
        for (int j=0;j<8;j++) v=(v>>1)^((0u-(v&1u))&0xedb88320u);
    }
    return ~v;
}

static int measure(void) {
    struct state s;
    us_t total=0, previous=0, last_new=now(), last_write=0, next_temp=0;
    int16_t temperature=0;
    static const char digits[]="0123456789abcdef";
    char line[24*BATCH+220];
    while (!stop) {
        int command=control(now());
        if (command) return command>0 ? verify(1) : -1;
        if (now()>=next_temp) {
            uint8_t b[2];
            if (readreg(0x20,b,2)) return -1;
            temperature=(int16_t)(b[0]+(b[1]<<8));
            next_temp=now()+1000000;
        }
        if (status(&s)) return -1;
        us_t produced=total*6+s.words;
        if (produced<previous || s.t-last_new>500000) {
            puts("IMU ERROR FIFO counter stalled or reversed");
            return -1;
        }
        if (produced>previous) { last_new=s.t; previous=produced; }
        /* Read immediately at 24 groups. If delayed, drain subsequent batches
         * without sleeping. Never synthesize a sample or discard old data. */
        if (s.words<BATCH*6) {
            nap((BATCH-s.words/6)*565-200);
            continue;
        }
        us_t before=now();
        if (readreg(DATA_L,buf,12*BATCH)) return -1;
        us_t done=now();
        total+=BATCH;
        us_t tx=now();
        int len=snprintf(line,sizeof line,"IMU FIFO %llu %llu %llu %llu %d %d %llu %llu ",
                         total,s.t,before,done,s.words,temperature,tx,last_write);
        if (len<=0 || (size_t)len+24*BATCH+11>sizeof line) return -1;
        for (int i=0;i<BATCH*12;i++) {
            line[len++]=digits[buf[i]>>4];
            line[len++]=digits[buf[i]&15];
        }
        uint32_t crc=crc32(line,len);
        snprintf(line+len,11," %08x\n",crc);
        /* Bound a non-reading client's write. SIGALRM interrupts write(2). */
        us_t start=now();
        if (write(STDOUT_FILENO,line,len+10)!=(ssize_t)(len+10)) return -1;
        last_write=now()-start;
        if ((total/BATCH)%720==0 && verify(1)) return -1;
        alarm(9);
    }
    return -1;
}

/* A GPIO can be claimed by the kernel without being exported in sysfs. */
static int check_iic_pins(void) {
    struct gpiochip_info chip = {0};
    int gpio = open("/dev/gpiochip1", O_RDONLY | O_CLOEXEC);
    if (gpio < 0 || ioctl(gpio, GPIO_GET_CHIPINFO_IOCTL, &chip) < 0 ||
        strcmp(chip.label, "gpio1") || chip.lines != 32)
        return 2;
    for (unsigned offset = 26; offset <= 27; ++offset) {
        struct gpioline_info line = {.line_offset = offset};
        if (ioctl(gpio, GPIO_GET_LINEINFO_IOCTL, &line) < 0)
            return 2;
        if ((line.flags & GPIOLINE_FLAG_KERNEL) || line.consumer[0])
            return 1;
    }
    close(gpio);
    return 0;
}

int main(int argc,char **argv) {
    if (argc == 2 && !strcmp(argv[1], "--check-iic-pins"))
        return check_iic_pins();
    if (argc!=2 || (strcmp(argv[1],"0x6b") && strcmp(argv[1],"0x6a"))) return 2;
    addr=(uint16_t)strtoul(argv[1],NULL,0);
    setvbuf(stdout,NULL,_IOLBF,0);
    struct sigaction sa={0};
    sa.sa_handler=request_stop;
    sigemptyset(&sa.sa_mask);
    sigaction(SIGTERM,&sa,NULL);
    sigaction(SIGINT,&sa,NULL);
    sigaction(SIGHUP,&sa,NULL);
    sigaction(SIGPIPE,&sa,NULL);
    sigaction(SIGALRM,&sa,NULL);
    alarm(9);
    fd=open("/dev/i2c-3",O_RDWR|O_CLOEXEC);
    if (fd<0 || ioctl(fd,I2C_SLAVE,addr)<0) {
        puts("IMU ERROR IIC3 unavailable or busy");
        return 3;
    }
    int result=start_imu() || measure();
    if (restore()) result=2;
    close(fd);
    return result;
}
