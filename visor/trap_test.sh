#!/bin/sh
# Un trap al dibujar un azulejo se queda en ese azulejo (`catch_unwind` de Rust): `visor/trap_test.sh SALIDA ARCHIVO.pdf`.
# Construye una copia del programa cuyo gancho hace fallar los azulejos de la primera página y mira que la captura salga.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$1"
out=$(cd "$1" && pwd)
cat > "$out/hook.blood" <<'HOOK'
namespace visor

fn tile_hook(key: TileKey) { assert key.page != 1 }
HOOK
VISOR_LTO=off sh "$here/build.sh" "$out" "$out/hook.blood"
status=0
"$out/teseo-visor" --shot "$out/trap.ppm" "$2" > "$out/trap.out" 2> "$out/trap.err" || status=$?
cat "$out/trap.err"
if [ "$status" = 0 ] && grep -q 'página 1: el dibujo de la página ha fallado' "$out/trap.err" && [ -s "$out/trap.ppm" ]; then
    echo "trap_test: el trap se queda en su azulejo"
else
    echo "trap_test: FALLA (salida $status)"
    exit 1
fi
