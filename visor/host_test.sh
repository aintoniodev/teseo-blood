#!/bin/sh
# Compila y corre `host_test.m` (solo macOS): `visor/host_test.sh SALIDA`.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$1"
clang -fobjc-arc -Wno-unused-function "$here/host_test.m" -framework Cocoa -o "$1/host_test"
"$1/host_test"
