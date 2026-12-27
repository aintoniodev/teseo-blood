#!/bin/sh
# Construye `teseo-visor`: `visor/build.sh SALIDA [GANCHO.blood]`.
#
# Como `teseo/build.sh`: una biblioteca estática de Blood con un `main` en C, porque solo así un trap al dibujar un
# azulejo no acaba con el proceso. Un `.a` no puede llevar las opciones de enlace de un paquete y `gpu` pide `-lobjc` en
# el suyo, así que se construye desde una copia sin esa línea.
# `GANCHO.blood` sustituye a `visor/hook.blood` en la copia: es el interruptor de la prueba de los traps.
# En macOS la ventana es `host.m` (AppKit). En Linux no hay ventana: `host.c`.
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
if [ -n "$hook" ]; then cp "$hook" "$src/visor/hook.blood"; fi

if [ "$(uname)" = Darwin ]; then
    grep -v 'macos: Link' "$src/gpu/package.blood" > "$src/gpu/package.new"
    mv "$src/gpu/package.new" "$src/gpu/package.blood"
fi

(cd "$src" && blood build visor --emit staticlib --lto "${VISOR_LTO:-full}" -o "$out/libvisor.a")
if [ "$(uname)" = Darwin ]; then
    clang -O2 -fobjc-arc "$src/visor/host.m" "$out/libvisor.a" -framework Cocoa -o "$out/teseo-visor"
else
    # Como en `teseo/build.sh`: con `--lto full` la biblioteca es bitcode de LLVM y solo la enlaza `lld`.
    clang -O2 "$src/visor/host.c" "$out/libvisor.a" -flto -fuse-ld=lld -lm -lpthread -ldl -o "$out/teseo-visor"
fi
rm -rf "$src"
