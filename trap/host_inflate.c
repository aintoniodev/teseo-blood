#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
uint64_t trap_inflate_run(uint64_t width, uint64_t rounds);
int32_t blood_last_trap_code(void);
int main(int argc, char **argv) {
    (void)argc;
    alarm(60);
    uint64_t rounds = strtoull(argv[2], 0, 10);
    uint64_t r = trap_inflate_run(strtoull(argv[1], 0, 10), rounds);
    printf("paginas %llu fallidas %llu mascara %llu codigo %d\n", (unsigned long long)(7 * rounds),
           (unsigned long long)(r >> 8), (unsigned long long)(r & 255), blood_last_trap_code());
    return 0;
}
