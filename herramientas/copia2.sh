#!/bin/bash
# copia2.sh PIEZA [ORIGEN]: copia privada de w/ORIGEN (por defecto, nuevo), ya apuntada al Rust nuevo, con su gemela limpia en base/.
W=/tmp/teseo-blood/w; B=/tmp/teseo-blood/base; O=${2:-nuevo}
[ -e $W/$1 ] && { echo "ya existe $1"; exit 1; }
mkdir -p $W/$1 $B/$1
for D in $W/$1 $B/$1; do rsync -a --exclude '*.bin' --exclude .blood --exclude target $W/$O/ $D/; done
echo $W/$1
