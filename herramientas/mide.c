/* mide.c: en Linux, lo que da `/usr/bin/time -l` de macOS y con sus mismos textos: tiempo real y de CPU, memoria máxima,
 * instrucciones y ciclos (solo de usuario, con los hilos y procesos hijos). Se usa igual: `mide -l ORDEN…`.
 * cc -O2 herramientas/mide.c -o mide */
#define _GNU_SOURCE
#include <linux/perf_event.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/resource.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static int cuenta(pid_t pid, uint64_t que) {
    struct perf_event_attr a;
    memset(&a, 0, sizeof a);
    a.type = PERF_TYPE_HARDWARE;
    a.size = sizeof a;
    a.config = que;
    a.disabled = a.enable_on_exec = a.inherit = 1;
    a.exclude_kernel = a.exclude_hv = 1;
    a.read_format = PERF_FORMAT_TOTAL_TIME_ENABLED | PERF_FORMAT_TOTAL_TIME_RUNNING;
    return (int)syscall(SYS_perf_event_open, &a, pid, -1, -1, PERF_FLAG_FD_CLOEXEC);
}

/* Lo contado; si el contador se ha repartido con otros, la estimación. -1 si no hay contador. */
static double leida(int fd) {
    uint64_t v[3];
    if (fd < 0 || read(fd, v, sizeof v) != sizeof v || v[2] == 0) return -1;
    return (double)v[0] * ((double)v[1] / (double)v[2]);
}

int main(int argc, char **argv) {
    int de = argc > 1 && !strcmp(argv[1], "-l") ? 2 : 1;
    if (argc <= de) { fprintf(stderr, "uso: mide [-l] ORDEN…\n"); return 2; }
    int listo[2];
    if (pipe(listo)) { perror("pipe"); return 2; }
    struct timespec t0, t1;
    pid_t pid = fork();
    if (pid < 0) { perror("fork"); return 2; }
    if (pid == 0) {
        char c;
        close(listo[1]);
        if (read(listo[0], &c, 1) != 1) _exit(127);
        close(listo[0]);
        execvp(argv[de], argv + de);
        perror(argv[de]);
        _exit(127);
    }
    close(listo[0]);
    int ins = cuenta(pid, PERF_COUNT_HW_INSTRUCTIONS), cic = cuenta(pid, PERF_COUNT_HW_CPU_CYCLES);
    clock_gettime(CLOCK_MONOTONIC, &t0);
    if (write(listo[1], "x", 1) != 1) return 2;
    close(listo[1]);
    int st;
    struct rusage u;
    while (wait4(pid, &st, 0, &u) < 0) {}
    clock_gettime(CLOCK_MONOTONIC, &t1);
    fprintf(stderr, "%12.2f real %12.2f user %12.2f sys\n", (double)(t1.tv_sec - t0.tv_sec) + (double)(t1.tv_nsec - t0.tv_nsec) / 1e9,
            (double)u.ru_utime.tv_sec + (double)u.ru_utime.tv_usec / 1e6, (double)u.ru_stime.tv_sec + (double)u.ru_stime.tv_usec / 1e6);
    fprintf(stderr, "%20lld  maximum resident set size\n", (long long)u.ru_maxrss * 1024);
    double i = leida(ins), c = leida(cic);
    if (i >= 0) fprintf(stderr, "%20.0f  instructions retired\n", i);
    if (c >= 0) fprintf(stderr, "%20.0f  cycles elapsed\n", c);
    return WIFEXITED(st) ? WEXITSTATUS(st) : 128 + WTERMSIG(st);
}
