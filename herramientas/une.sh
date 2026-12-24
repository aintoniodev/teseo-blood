#!/bin/bash
# une.sh PIEZA DESTINO: aplica PIEZA.patch sobre w/DESTINO mezclando a tres bandas con base/PIEZA.
W=/tmp/teseo-blood; cd $W/w/$2 || exit 1
for f in $(grep '^+++ ' $W/w/$1.patch | awk '{print $2}' | sed 's:^b/blood/::'); do
  mine=$W/w/$1/$f; base=$W/base/$1/$f
  if [ ! -e $mine ]; then echo "BORRADO $f"; continue; fi
  mkdir -p $(dirname $f)
  if [ ! -e $f ]; then cp $mine $f; echo "nuevo $f"
  elif [ ! -e $base ]; then echo "CHOCA nuevo en los dos: $f"
  else git merge-file -L arbol -L base -L $1 $f $base $mine && echo "mezcla $f" || echo "CONFLICTO $f"; fi
done
