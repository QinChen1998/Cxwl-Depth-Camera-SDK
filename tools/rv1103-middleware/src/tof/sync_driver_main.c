/* Reuse the delivered driver with verified configuration and SPI/INT readout. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "tmf8829_driver.h"
#include "tmf8829_shim.h"


#include <fcntl.h>
#include <unistd.h>

#include <poll.h>
#include <time.h>
#include <sys/ioctl.h>
#include <linux/gpio.h>
static int irq_fd=-1;
static const char *schedule_path;
static int schedule_failed;
static int schedule_initial_start(tmf8829_chip *chip);
static int schedule_check_and_read(tmf8829_chip *chip);
static unsigned long long irq_now(void){struct timespec t;clock_gettime(CLOCK_MONOTONIC,&t);return (unsigned long long)t.tv_sec*1000000000ULL+t.tv_nsec;}
static int irq_open(void){int fd=open("/dev/gpiochip1",O_RDONLY);if(fd<0)return -1;struct gpiochip_info info;memset(&info,0,sizeof(info));if(ioctl(fd,GPIO_GET_CHIPINFO_IOCTL,&info)||strcmp(info.label,"gpio1")){close(fd);return -1;}
 struct gpioevent_request r;memset(&r,0,sizeof(r));r.lineoffset=25;r.handleflags=GPIOHANDLE_REQUEST_INPUT;r.eventflags=GPIOEVENT_REQUEST_FALLING_EDGE;strcpy(r.consumer_label,"tof-irq-readout");int rc=ioctl(fd,GPIO_GET_LINEEVENT_IOCTL,&r);close(fd);if(rc)return -1;irq_fd=r.fd;return 0;}
static int irq_readout(tmf8829_chip *chip){struct pollfd p={irq_fd,POLLIN,0};int r=poll(&p,1,schedule_path ? 20 : 200);if(r<=0)return 0;struct gpioevent_data e;if(read(irq_fd,&e,sizeof(e))!=sizeof(e))return -1;
 fprintf(stderr,"INT_READOUT event_ns=%llu receive_ns=%llu\n",(unsigned long long)e.timestamp,irq_now());return tmf8829_app_process_irq(chip);}

static unsigned char saved_page[TMF8829_CFG_PAGE_SIZE], saved_f4;
static int gate_active;
static int pin_write(const char *file,const char *value){int fd=open(file,O_WRONLY);if(fd<0)return -1;int n=write(fd,value,strlen(value));close(fd);return n==(int)strlen(value)?0:-1;}
static int configure_gate(tmf8829_chip *chip){
 if(!getenv("SYNC_GPIO6_GATE"))return 0;
 tmf8829Driver *d=&chip->tof_core;
 if(tmf8829CmdLoadConfigPage(d)||rxReg(d,d->i2cSlaveAddress,0x22,TMF8829_CFG_PAGE_SIZE,d->config))return -1;
 memcpy(saved_page,d->config,sizeof(saved_page));
 if(rxReg(d,d->i2cSlaveAddress,0xf4,1,&saved_f4))return -1;
 gate_active=1;
 int mode=atoi(getenv("SYNC_GPIO6_GATE"));if(mode!=2&&mode!=3)return -1;
 d->config[0x86-0x22]=mode;
 if(txReg(d,d->i2cSlaveAddress,0x22,TMF8829_CFG_PAGE_SIZE,d->config)||tmf8829CmdWritePage(d))return -1;
 unsigned char f4=saved_f4&0xf0;
 if(txReg(d,d->i2cSlaveAddress,0xf4,1,&f4))return -1;
 unsigned char check;
 if(rxReg(d,d->i2cSlaveAddress,0xf4,1,&check)|| (check&15))return -1;
 if(tmf8829CmdLoadConfigPage(d)||rxReg(d,d->i2cSlaveAddress,0x22,TMF8829_CFG_PAGE_SIZE,d->config)||d->config[0x86-0x22]!=mode)return -1;
 if(!getenv("SYNC_EXTERNAL_PWM") && (pin_write("/sys/class/gpio/gpio57/edge","none")||pin_write("/sys/class/gpio/gpio57/direction","low")))return -1;
 fprintf(stderr,"GATE_READY gpio6_func=0 cfg_gpio6=%d initial=LOW saved_f4=%u saved_cfg6=%u\n",mode,saved_f4,saved_page[0x86-0x22]);return 0;
}
static void sync_cleanup(tmf8829_chip *chip){
 if(gate_active){tmf8829Driver*d=&chip->tof_core;pin_write("/sys/class/gpio/gpio57/direction","in");
 int rc=tmf8829CmdLoadConfigPage(d);if(!rc){memcpy(d->config,saved_page,sizeof(saved_page));rc=txReg(d,d->i2cSlaveAddress,0x22,sizeof(saved_page),saved_page);if(!rc)rc=tmf8829CmdWritePage(d);}
 int f=txReg(d,d->i2cSlaveAddress,0xf4,1,&saved_f4);unsigned char b=255;rxReg(d,d->i2cSlaveAddress,0xf4,1,&b);
 fprintf(stderr,"GATE_RESTORE page_rc=%d f4_rc=%d f4=%u direction=input\n",rc,f,b);gate_active=0;}
 if(irq_fd>=0){close(irq_fd);irq_fd=-1;}
 tmf8829_cleanup(chip);
}

static int verified_setting(tmf8829_chip *chip, tmf8829_cfg_t *cfg)
{
    int rc = tmf8829SettingConfiguration(chip, cfg);
    if (rc != 0) { fprintf(stderr, "HOST_CONFIG_ERROR rc=%d\n", rc); return rc; }
    tmf8829Driver *driver = &chip->tof_core;
    if (tmf8829CmdLoadConfigPage(driver) != 0) return -1;
    /* Unlike the upstream GetConfiguration, check the bus read return code. */
    if (rxReg(driver, driver->i2cSlaveAddress, TMF8829_CFG_PERIOD_MS_LSB,
              TMF8829_CFG_PAGE_SIZE, driver->config) != 0) return -1;
    unsigned char *c = driver->config;
    unsigned period = c[0] | (c[1] << 8);
    unsigned iterations = c[2] | (c[3] << 8);
    unsigned short_it = c[0x4a-0x22] | (c[0x4b-0x22] << 8);
    unsigned threshold = c[0x53-0x22];
    unsigned result = c[TMF8829_CFG_RESULT_FORMAT-0x22];
    int is48 = cfg->fpMode == TMF8829_CMD_STAT__cmd_stat__CMD_LOAD_CFG_48X32 ||
               cfg->fpMode == TMF8829_CMD_STAT__cmd_stat__CMD_LOAD_CFG_48X32_HIGH_ACCURACY;
    /* On this board firmware 1.2.194.0 reads 100k as 99k and 800k as 799k
     * in 48x32. Accept only exact or one-step-lower counters on this firmware,
     * and report actual values. Larger/unrelated register differences fail. */
    int same_fw = driver->device.appVersion[0] == 1 && driver->device.appVersion[1] == 2 &&
                  driver->device.appVersion[2] == 194 && driver->device.appVersion[3] == 0;
    unsigned wanted_it = (unsigned)cfg->iteration;
    unsigned wanted_short = (unsigned)cfg->shortIteration;
    int it_ok = iterations == wanted_it || (is48 && same_fw && iterations > 0 && iterations + 1 == wanted_it);
    int short_ok = short_it == wanted_short || (is48 && same_fw && short_it > 0 && short_it + 1 == wanted_short);
    int exact_match = iterations == wanted_it && short_it == wanted_short;
    unsigned dual = c[TMF8829_CFG_ENABLE_DUAL_MODE-0x22] & 3;
    if (dual != (unsigned)cfg->dualMode) {
        fprintf(stderr, "HOST_READBACK_MISMATCH dual=%u requested=%u\n",dual,(unsigned)cfg->dualMode);
        return -1;
    }
    if (period != (unsigned)cfg->period || !it_ok || !short_ok || threshold != (unsigned)cfg->conf_threshold ||
        result != (unsigned)cfg->resultFormat) {
        fprintf(stderr, "HOST_READBACK_MISMATCH actual: period=%u iterations=%u short=%u threshold=%u result=%u; requested: period=%u iterations=%u short=%u threshold=%u result=%u\n",
                period, iterations, short_it, threshold, result, (unsigned)cfg->period,
                (unsigned)cfg->iteration, (unsigned)cfg->shortIteration,
                (unsigned)cfg->conf_threshold, (unsigned)cfg->resultFormat);
        return -1;
    }
    const char *path = getenv("TMF_HOST_READBACK");
    if (!path) return -1;
    char tmp[256];
    if (snprintf(tmp, sizeof(tmp), "%s.tmp", path) >= (int)sizeof(tmp)) return -1;
    FILE *f = fopen(tmp, "w");
    if (!f) return -1;
    fprintf(f, "{\"verified\":true,\"exact_match\":%s,\"period_ms\":%u,\"iterations\":%u,"
            "\"short_iterations\":%u,\"threshold\":%u,\"result_format\":%u,"
            "\"dual_mode\":%u,\"fp_mode\":%u,\"fov_correction\":%u,\"sensor_id\":\"%u\","
            "\"firmware\":\"%u.%u.%u.%u\"}\n",
            exact_match ? "true" : "false", period, iterations, short_it, threshold, result, dual, c[4], c[0x78-0x22],
            driver->device.deviceSerialNumber, driver->device.appVersion[0],
            driver->device.appVersion[1], driver->device.appVersion[2], driver->device.appVersion[3]);
    if (fclose(f) != 0 || rename(tmp, path) != 0) return -1;
    if(getenv("SYNC_VERIFY_INT")) {
 unsigned char f4=255;
 if(rxReg(driver,driver->i2cSlaveAddress,0xf4,1,&f4))return -1;
 fprintf(stderr,"INT_READBACK gpio6_func=%u cfg_gpio6=%u f4=%u\n",f4&15,c[0x86-0x22],f4);
 if((f4&15)!=1||c[0x86-0x22]!=0)return -1;
 if(irq_open()){perror("IRQ_OPEN");return -1;}
 fprintf(stderr,"IRQ_DRIVEN_READY gpio=57 edge=falling fallback_polling=disabled\n");
 }
 return configure_gate(chip);
}

#define tmf8829_cleanup sync_cleanup
#define tmf8829SettingConfiguration verified_setting
#define tmf8829_app_process_irq schedule_check_and_read
#define TMF8829_REFERENCE_SCHEDULE
#define main driver_original_main
#include "main.c"
#undef main
#undef TMF8829_REFERENCE_SCHEDULE
#undef tmf8829_app_process_irq
#include "tof_schedule.h"
#include "parent_watch.h"
int main(int argc, char **argv)
{
    if (start_parent_watch() != 0) return 1;
    setvbuf(stdout, NULL, _IOLBF, 0);
    schedule_path = getenv("RV1103_TOF_SCHEDULE_PATH");
    return driver_original_main(argc, argv);
}
