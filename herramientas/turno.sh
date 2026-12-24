#!/bin/bash
# turno.sh ORDEN…: ejecuta la orden cuando hay uno de los N huecos libre (TURNOS, por defecto 5), por orden de llegada. Para compilar, probar y comparar.
D=/tmp/teseo-blood/turnos; C=$D/cola; mkdir -p $C; N=${TURNOS:-5}
q=$C/$(perl -MTime::HiRes=time -e 'printf "%.6f",time').$$; : > $q; trap 'rm -f '$q EXIT; trap 'exit 143' TERM INT
while :; do
  first=; for t in $(ls $C | sort -n); do if kill -0 ${t##*.} 2>/dev/null; then first=$t; break; else rm -f $C/$t; fi; done
  if [ "$C/$first" = $q ]; then for i in $(seq $N); do h=$D/$i
    p=$(cat $h 2>/dev/null); if [ -n "$p" ] && ! kill -0 $p 2>/dev/null; then rm -f $h; fi
    if (set -C; echo $$ > $h) 2>/dev/null; then rm -f $q; trap 'rm -f '$h EXIT; nice "$@"; exit $?; fi
  done; fi; sleep 0.$((RANDOM%5+4)); done
