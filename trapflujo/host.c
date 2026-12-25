#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
uint64_t trapflujo_run(const uint8_t *path, uint64_t len, uint64_t rounds);
int main(int argc, char **argv) {
    if (argc != 3) return 2;
    alarm(60);
    uint64_t rounds = strtoull(argv[2], 0, 10);
    uint64_t wrong = trapflujo_run((const uint8_t *)argv[1], strlen(argv[1]), rounds);
    printf("paginas %llu mal %llu\n", (unsigned long long)(48 * rounds), (unsigned long long)wrong);
    return wrong != 0;
}
