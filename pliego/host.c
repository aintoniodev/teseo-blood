/* La puerta de `pliego`: el programa de Blood es una biblioteca estática, así un trap no acaba con el proceso y aquí se
 * pueden borrar las salidas a medio escribir, como hace el `Drop` de Rust durante un pánico. */
#include <signal.h>
#include <stdint.h>
#include <unistd.h>

#define SLOT 8192

uint64_t pliego_run(uint64_t argc, uint64_t argv, uint64_t slots);

static char pending[2][SLOT];

int main(int argc, char **argv) {
    /* Como Rust: escribir en una tubería cerrada da un error, no una señal. */
    signal(SIGPIPE, SIG_IGN);
    uint64_t r = pliego_run((uint64_t)argc, (uint64_t)(uintptr_t)argv, (uint64_t)(uintptr_t)pending);
    if (r >= 256) return (int)(r - 256);
    for (int i = 0; i < 2; i++)
        if (pending[i][0]) unlink(pending[i]);
    return 101;
}
