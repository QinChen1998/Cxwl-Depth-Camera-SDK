#ifndef HOST_PARENT_WATCH_H
#define HOST_PARENT_WATCH_H
#include <pthread.h>
#include <signal.h>
#include <unistd.h>
#include <stdint.h>
/* PDEATHSIG follows the spawning Linux thread, not the whole HTTP process.
 * Watch getppid instead: request threads finish normally after /start. */
static void *watch_parent(void *arg) {
    pid_t parent = (pid_t)(intptr_t)arg;
    for (;;) {
        usleep(500000);
        if (getppid() != parent) { kill(getpid(), SIGTERM); return NULL; }
    }
}
static int start_parent_watch(void) {
    pthread_attr_t attr;
    pthread_t thread;
    pthread_attr_init(&attr);
    pthread_attr_setstacksize(&attr, 65536);
    pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);
    int rc = pthread_create(&thread, &attr, watch_parent, (void *)(intptr_t)getppid());
    pthread_attr_destroy(&attr);
    return rc;
}
#endif
