# Teseo en Blood

[Teseo](https://github.com/aintoniodev/teseo), un lector de PDF escrito en Rust para [pdf-arena](https://github.com/devruso-php-caca/pdf-arena), portado a [Blood](https://blood-lang.org/) 0.0.19.

**En obras.** La regla es dar los mismos bytes que Rust, errores incluidos. El port coincide con el Teseo del 23 de diciembre de 2026 (`f649d0fc`); ahora se están portando los cambios hasta `3e96b466`, así que muchas páginas aún no salen igual que en el Rust de hoy.

```sh
sh teseo/build.sh SALIDA            # crea SALIDA/teseo
SALIDA/teseo fichero.pdf 1000 PREFIJO 1
```

- `PORTAR.md`: reglas del port y lo que queda pendiente.
- `NUEVO.md`: lo que falta para alcanzar a Rust.
- `comparar/`: programas que comparan cada módulo con el de Rust. Esperan encontrar Rust y los PDF bajo `/tmp/teseo-blood`.
- `herramientas/`: notas y guiones de trabajo.

La licencia es la de Teseo ([LICENSE](LICENSE)); los materiales de terceros están en [NOTICE](NOTICE), que usa las rutas del repositorio de Rust. Su sección 2 remite a la licencia de Liberation Sans, copiada en `licencias/`.
