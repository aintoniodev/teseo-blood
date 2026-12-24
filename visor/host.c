/* La puerta de `teseo-visor` donde no hay ventana: el programa de Blood es una biblioteca estática, que es como un trap
 * al dibujar un azulejo no acaba con el proceso. Sin tabla de funciones, los modos sin ventana valen igual. */
#include <signal.h>
#include <stdint.h>

uint64_t teseo_visor_run(uint64_t argc, uint64_t argv, uint64_t host);

int main(int argc, char **argv) {
    /* Como Rust: escribir en una tubería cerrada da un error, no una señal. */
    signal(SIGPIPE, SIG_IGN);
    uint64_t r = teseo_visor_run((uint64_t)argc, (uint64_t)(uintptr_t)argv, 0);
    return r < 256 ? 101 : (int)(r - 256);
}
