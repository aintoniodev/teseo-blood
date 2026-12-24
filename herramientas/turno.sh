#!/bin/bash
# turno.sh ORDEN…: ejecuta la orden cuando hay uno de los N huecos libre (TURNOS, por defecto 6 en Linux y 4 en macOS). Para compilar, probar y comparar.
D=/tmp/teseo-blood/turnos; mkdir -p $D; N=${TURNOS:-$([ "$(uname)" = Linux ] && echo 6 || echo 4)}
while :; do for i in $(seq $N); do h=$D/$i
  if (set -C; echo $$ > $h) 2>/dev/null; then trap 'rm -f '$h EXIT; trap 'exit 143' TERM INT; nice "$@"; exit $?; fi
  p=$(cat $h 2>/dev/null); if [ -n "$p" ] && ! kill -0 $p 2>/dev/null; then [ "$(cat $h 2>/dev/null)" = "$p" ] && rm -f $h; fi
done; sleep 1.$((RANDOM%9)); done
