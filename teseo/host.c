/* La puerta de `teseo`: el programa de Blood es una biblioteca estática, que es como un trap en una página no acaba
 * con el proceso. */
#include <signal.h>
#include <stdint.h>
#ifdef __GLIBC__
#include <malloc.h>
#endif

uint64_t teseo_run(uint64_t argc, uint64_t argv);

int main(int argc, char **argv) {
    /* Como Rust: escribir en una tubería cerrada da un error, no una señal. */
    signal(SIGPIPE, SIG_IGN);
#ifdef __GLIBC__
    /* glibc sube sola este umbral hasta 32 MB, y entonces las imágenes ya soltadas de una página se quedan en el proceso
     * durante las siguientes. Fijo, lo grande vuelve al sistema al soltarlo. Una arena por hilo guarda además lo suyo, y los
     * búferes de Blood ya se reciclan por hilo: con dos basta. */
    mallopt(M_ARENA_MAX, 2);
    mallopt(M_MMAP_THRESHOLD, 4 << 20);
    mallopt(M_TRIM_THRESHOLD, 8 << 20);
#endif
    uint64_t r = teseo_run((uint64_t)argc, (uint64_t)(uintptr_t)argv);
    return r < 256 ? 101 : (int)(r - 256);
}
