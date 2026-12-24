#!/bin/sh
# Construye `teseo` y `teseo-verify`: `teseo/build.sh SALIDA [GANCHO.blood]`.
#
# `teseo` es una biblioteca estática de Blood con un `main` de C (`host.c`): solo así un trap en una página no acaba
# con el proceso. Un `.a` no puede llevar las opciones de enlace de un paquete y `gpu` pide `-lobjc` en el suyo, así
# que se construye desde una copia sin esa línea y la opción se le da a `clang`.
# La copia usa su propio almacén, que se borra con ella (con el de la carpeta original, Blood lee también su `gpu`): cada
# construcción empieza de cero.
# `GANCHO.blood` sustituye a `teseo/hook.blood` en la copia: es el interruptor de la prueba de los traps.
set -eu
top=$(cd "$(dirname "$0")/.." && pwd)
mkdir -p "$1"
out=$(cd "$1" && pwd)
hook=""
if [ $# -ge 2 ]; then hook=$(cd "$(dirname "$2")" && pwd)/$(basename "$2"); fi
export PATH="$HOME/.blood/bin:$PATH"

src=$out/src
rm -rf "$src"
mkdir -p "$src"
(cd "$top" && tar cf - --exclude .blood --exclude target .) | (cd "$src" && tar xf -)
if [ -n "$hook" ]; then cp "$hook" "$src/teseo/hook.blood"; fi

if [ "$(uname)" = Darwin ]; then
    grep -v 'macos: Link' "$src/gpu/package.blood" > "$src/gpu/package.new"
    mv "$src/gpu/package.new" "$src/gpu/package.blood"
    # El programa de Rust dibuja en el hilo principal; aquí los marcos son más grandes: 64 MiB de pila.
    libs="-lobjc -Wl,-stack_size,0x4000000"
else
    # Con `--lto full` la biblioteca es bitcode de LLVM: solo la enlaza `lld`, que hace ahí la optimización.
    libs="-flto -fuse-ld=lld -lm -lpthread -ldl"
fi

(cd "$src" && blood build teseo --emit staticlib --lto full -o "$out/libteseo.a")
# shellcheck disable=SC2086
clang -O2 "$src/teseo/host.c" "$out/libteseo.a" $libs -o "$out/teseo"
if [ -z "$hook" ]; then
    (cd "$src" && blood build verify.main --release --lto full -o "$out/teseo-verify")
fi
rm -rf "$src"
