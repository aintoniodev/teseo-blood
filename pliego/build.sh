#!/bin/sh
# Construye `pliego`: `pliego/build.sh SALIDA`, que deja `SALIDA/pliego`.
#
# Como `teseo/build.sh`: una biblioteca estática de Blood con un `main` de C (`host.c`). Un `.a` no puede llevar las
# opciones de enlace de un paquete y `gpu` pide `-lobjc` en el suyo, así que se construye desde una copia sin esa línea y
# la opción se le da a `clang`. La copia usa su propio almacén, que se borra con ella.
set -eu
top=$(cd "$(dirname "$0")/.." && pwd)
mkdir -p "$1"
out=$(cd "$1" && pwd)
export PATH="$HOME/.blood/bin:$PATH"

src=$out/src
rm -rf "$src"
mkdir -p "$src"
(cd "$top" && tar cf - --exclude .blood --exclude target .) | (cd "$src" && tar xf -)

if [ "$(uname)" = Darwin ]; then
    grep -v 'macos: Link' "$src/gpu/package.blood" > "$src/gpu/package.new"
    mv "$src/gpu/package.new" "$src/gpu/package.blood"
    # El programa de Rust dibuja en el hilo principal; aquí los marcos son más grandes: 64 MiB de pila.
    libs="-lobjc -Wl,-stack_size,0x4000000"
else
    libs="-lm -lpthread -ldl"
fi

(cd "$src" && blood build pliego --emit staticlib --lto full -o "$out/libpliego.a")
# shellcheck disable=SC2086
clang -O2 "$src/pliego/host.c" "$out/libpliego.a" $libs -o "$out/pliego"
rm -rf "$src"
