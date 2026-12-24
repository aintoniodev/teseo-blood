/* La puerta de `teseo`: el programa de Blood es una biblioteca estática, que es como un trap en una página no acaba
 * con el proceso. */
#include <signal.h>
#include <stdint.h>

uint64_t teseo_run(uint64_t argc, uint64_t argv);

int main(int argc, char **argv) {
    /* Como Rust: escribir en una tubería cerrada da un error, no una señal. */
    signal(SIGPIPE, SIG_IGN);
    uint64_t r = teseo_run((uint64_t)argc, (uint64_t)(uintptr_t)argv);
    return r < 256 ? 101 : (int)(r - 256);
}
