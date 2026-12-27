# Teseo en Blood

Lector de PDF para [pdf-arena](https://github.com/devruso-php-caca/pdf-arena), escrito en [Blood](https://blood-lang.org/) 0.0.19, sin dependencias. Nació como port del [Teseo en Rust](https://github.com/aintoniodev/teseo) y ha seguido por su cuenta: es más rápido y su dibujo ya no es idéntico al de Rust.

```sh
sh teseo/build.sh SALIDA            # crea SALIDA/teseo
SALIDA/teseo fichero.pdf 1000 PREFIJO 1
```

- `NUEVO.md`: diferencias con el Rust y notas de trabajo.
- `PORTAR.md`: reglas con las que se hizo el port.
- `comparar/`: programas que comparan cada módulo con el de Rust. Esperan encontrar Rust y los PDF bajo `/tmp/teseo-blood`.
- `herramientas/`: notas y guiones de trabajo.

La licencia es la de Teseo ([LICENSE](LICENSE)); los materiales de terceros están en [NOTICE](NOTICE), que usa las rutas del repositorio de Rust. Las licencias de las fuentes Liberation y TeX Gyre están en `licencias/`; en `licencias/tex-gyre/` también está cómo se modificaron.
