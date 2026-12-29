/* Por dónde iba cada documento: `~/.local/state/teseo-visor/paginas` (o `$XDG_STATE_HOME`), una línea por archivo con
 * el sitio y la ruta, el último usado primero. El sitio lo empaqueta Blood (`Viewer.reading_place`); aquí solo se guarda.
 * Lo incluyen `host.m` y `host_linux.c`. Cualquier fallo se calla: perder el sitio no debe impedir leer. */
#include <errno.h>
#include <inttypes.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

enum { PLACES_MAX = 500 };

/* La ruta completa del documento, o NULL. Hay que liberarla. */
static char *place_document(uint64_t path, uint64_t len) {
    char *given = strndup((const char *)(uintptr_t)path, (size_t)len);
    char *full = given ? realpath(given, NULL) : NULL;
    free(given);
    if (full && strchr(full, '\n')) {
        free(full);
        full = NULL;
    }
    return full;
}

/* La ruta de la lista; con `make`, crea antes sus carpetas. 0 si no cabe o no hay carpeta personal. */
static int place_list(char *out, size_t size, int make) {
    const char *state = getenv("XDG_STATE_HOME"), *home = getenv("HOME");
    int n;
    if (state && state[0] == '/') n = snprintf(out, size, "%s/teseo-visor/paginas", state);
    else if (home && home[0] == '/') n = snprintf(out, size, "%s/.local/state/teseo-visor/paginas", home);
    else return 0;
    if (n < 0 || (size_t)n >= size) return 0;
    for (char *at = out + 1; make && (at = strchr(at, '/')); at++) {
        *at = 0;
        int failed = mkdir(out, 0700) != 0 && errno != EEXIST;
        *at = '/';
        if (failed) return 0;
    }
    return 1;
}

/* Parte una línea en sitio y ruta. NULL si no vale. */
static char *place_parse(char *line, uint64_t *place) {
    char *end;
    line[strcspn(line, "\n")] = 0;
    *place = strtoull(line, &end, 10);
    return end != line && *end == '\t' ? end + 1 : NULL;
}

/* El sitio guardado de un documento, o 0. */
static uint64_t host_load_place(uint64_t path, uint64_t len, uint64_t unused) {
    (void)unused;
    char list[PATH_MAX], *document = place_document(path, len), *line = NULL;
    size_t room = 0;
    uint64_t found = 0;
    FILE *in = document && place_list(list, sizeof list, 0) ? fopen(list, "r") : NULL;
    while (in && !found && getline(&line, &room, in) > 0) {
        uint64_t place;
        char *name = place_parse(line, &place);
        if (name && strcmp(name, document) == 0) found = place;
    }
    if (in) fclose(in);
    free(line);
    free(document);
    return found;
}

/* Guarda el sitio. Escribe una lista nueva y la cambia por la vieja, para no dejarla nunca a medias. */
static uint64_t host_save_place(uint64_t path, uint64_t len, uint64_t place) {
    char list[PATH_MAX], fresh[PATH_MAX + 32], *document = place_document(path, len), *line = NULL;
    size_t room = 0;
    if (!document || !place_list(list, sizeof list, 1)) {
        free(document);
        return 0;
    }
    snprintf(fresh, sizeof fresh, "%s.%ld", list, (long)getpid());
    FILE *out = fopen(fresh, "w");
    if (out) {
        fprintf(out, "%" PRIu64 "\t%s\n", place, document);
        FILE *in = fopen(list, "r");
        for (int kept = 1; in && kept < PLACES_MAX && getline(&line, &room, in) > 0;) {
            uint64_t old;
            char *name = place_parse(line, &old);
            if (!name || strcmp(name, document) == 0) continue;
            fprintf(out, "%" PRIu64 "\t%s\n", old, name);
            kept++;
        }
        if (in) fclose(in);
        int failed = ferror(out);
        failed |= fclose(out) != 0;
        if (failed || rename(fresh, list) != 0) unlink(fresh);
    }
    free(line);
    free(document);
    return 0;
}
