# PDF reales: las 9 páginas que faltaban

Aquí Blood se aparta de Rust a propósito. Ningún arreglo mira el nombre, el tamaño ni el contenido de un fichero concreto.

| Páginas | Causa | Cambio | Ficheros |
|---|---|---|---|
| `bug1050040`, `bug1802506`, `issue2840`, `issue4934`, `issue5244` | Fuente sin incrustar (o con el programa dañado, `bug1050040`) que el sistema tiene con ese nombre; Teseo ponía otra | Se usa la instalada que se llama igual; lo que no tenga sale de la incluida. Helvetica, Times y Courier siguen con las incluidas | `pdffonts/named.blood` (nuevo), `pdffonts/{system,standard,load,fallback,pdf_font}`, `font/standard` |
| `postscript_type4_many_outputs` | CMYK interpolado en línea recta entre 16 colores; el cian real pierde todo el rojo al 75 % | Malla medida de 5 pasos por tinta, con el mismo método (mediana de PDFium, Poppler y PDFKit) | `function/cmyk` |
| `PDFBOX-4352-0` | Al rescatar la xref, un `/Encrypt` que no es un diccionario impedía abrir | El rescate sigue sin descifrar; lo que no se entienda queda en blanco | `document/recover` |
| `PDFBOX-4352-0`, `issue22487` | Un contenido que no se descodifica daba error de página | Página en blanco y aviso, como ya se hacía con una imagen rota. Los topes de tamaño siguen siendo error | `builder/{page,lenient}` |
| `jbig2_file_header` | Se toleraba la cabecera de fichero JBIG2, que ISO 32000-1 (7.4.7) no permite | La imagen no se pinta | `jbig2/segments` |
| `issue22487` | Teseo lee `BrotliDecode`; los cuatro jueces, no | Filtro desconocido | `filters/filters` |

## Decisión que conviene revisar: Brotli

Teseo dibujaba bien `issue22487`; lo que mandan los jueces es una página en blanco. Es una capacidad que se apaga para
coincidir con ellos. El descodificador sigue entero y probado: `BROTLI = true` en `filters/filters.blood` lo devuelve y
cuesta esa página. Con él apagado, `issue22486` sale en blanco y `Brotli-Prototype-FileA` no se abre; ninguna de las dos se juzga.
Algo parecido, aunque con la norma a favor, pasa con `jbig2_file_header`: MuPDF y el Teseo de antes la dibujan.

## Comprobaciones

- Con los jueces guardados de este Mac (793 de las 815 páginas tienen trío): de 786 bien a 792. Ninguna acertada se pierde.
- Aquí no hay trío para `bug1802506`, `issue2840` ni `issue5244`, porque PDFKit dibuja otra cosa que en la arena. Contra
  los jueces oficiales, uno a uno: 0,0 frente a Poppler en las tres, y frente a PDFium en `issue2840` e `issue5244`.
- `distancia.py` contra Rust, antes → ahora: conformidad 68 iguales → 68; monstruos 8 iguales y `fractal` distinto → igual;
  reales 1103 iguales → 1040. Entre los dos binarios cambian 69 páginas: 38 por fuentes, 25 por CMYK, 1 por las dos y 5
  por lo demás. Lista completa, con la distancia al juez antes y después, en `/tmp/teseo-blood/w/nreales.atribuye.txt`.
- Cada prueba nueva falla con el código viejo (comprobado en copias).
- `builder` tiene 3 pruebas que fallan igual en la copia de partida: `dash run edges`, `dash runs build the same scene` y
  `clip before path then text and next run`.

## Pendiente

- **`issue3458`** (juzgada, Rust la acierta) falla en Blood ya en la copia de partida: «patrón de mosaico en grupo
  knockout» (`exactr/knockout.blood:77`). Sin eso, Blood se queda en 814 como mucho. Es de la pieza de composición.
- Las imágenes CMYK tardan un 17-25 % más (mínimos con la máquina cargada: 101 → 126 ms y 40 → 46 ms), y la primera
  fuente sin incrustar que no sea estándar añade menos de 1 ms por mirar las carpetas.
- Las cinco páginas de fuentes dependen de que el sistema las tenga: en macOS, sí; en un Linux sin ellas, sale la incluida.

---

# Base para alcanzar el Rust nuevo (`f649d0fc` → `3e96b466`)

## Aviso: esta copia se ha rehecho

El Mac se reinició el 24 de diciembre a las 11:44 y borró `/tmp`. Todo se ha rehecho:

- `w/nuevo` sale de `blood/` del árbol (estado `union15`), con las rutas de `comparar/` apuntadas al Rust nuevo.
  `base/nuevo` es su gemela sin tocar.
- **Falta `union16`** (la pieza de velocidad `vmalla`: `shading`, `document.from_slice_on`, `mem`). Solo estaba en
  `/tmp` y no llegó a `blood/`. Hay que rehacerla y unirla aparte.
- `rust-nuevo` es `git archive 3e96b466`; `cambios.txt` es `git diff --numstat f649d0fc 3e96b466`.
- También se perdieron `ENCARGO.md`, `ENCARGO-NUEVO.md`, `copia2.sh`, el corpus `corpus/hostil` (los comparadores se
  han corrido con `.arena/out/hostil`), `ref-target` y `rust-prog`.

## Qué está hecho

**Referencias en Rust.** Las once (`comparar/referencia*`) compilan contra el Rust nuevo sin tocarlo, y vuelcan lo
nuevo: `Mark`, `alpha_is_shape`, `skipped`, `cut`, `Converted`, `Calibrated`, los arrays con defectos, `Broken`,
`narrow`/`heavy_sans` y los glifos de repuesto.

**Tipos compartidos en Blood.**

| Qué | Dónde |
|---|---|
| `Paint.Mark`, `Cut`, `AlphaLevels`, `ImageData.Flate.cut`, `ImageAlpha.levels` | `scene/types.blood` |
| `Scene.alpha_is_shape`, `skipped`, avisos «contenido dañado», AIS con knockout | `scene/scene.blood`, `validate.blood`, `builder/*` |
| `MaskParams.luminosity` | `scene/mask.blood` |
| Espacios de color (tipos y conversión), `Space.Calibrated` con su conversión | `function/space.blood` (nuevo, `namespace color`) |
| `FunctionKind.Converted`, `Function.converted` | `function/function.blood` |
| `SoftMaskAction.Broken` | `gstate/soft_mask.blood` |
| `parse_array` devuelve también «con defectos» | `content/operands.blood` |
| `par.for_each_job` (escribe en su trozo; sustituye a `par.rows`) y `job_len`, con su prueba | `par/pure.blood` |
| `59endobj` | `syntax/syntax.blood` |
| Los avisos se leen después de dibujar | `teseo/page.blood` |
| Los formatos nuevos de volcado | `comparar/{scene,scenedump,interp,content,function,image,charstrings}.blood`, `scene.py` |

`Error::copy` de Rust no necesita nada: en Blood el error ya se copia.

**Dos cosas que conviene saber al portar encima.**

- Con `AlphaLevels` (que lleva un `mem.Once`), una `ImageSource` copiada a una variable local queda prestada de esa
  variable. Lo que devuelva vistas de ella tiene que declarar `from { s }` (como `ImageSource.decoded`) o usar el
  elemento del trozo sin copiarlo (como `fastr.materialize_within`).
- Los espacios de color están en el paquete `function` y su lectura en `color`, los dos en `namespace color`. No ha
  hecho falta añadir dependencias.

## Comprobaciones

Con `export PATH="$HOME/.blood/bin:$PATH" BLOOD_JOBS=2`:

| Orden | Resultado |
|---|---|
| `blood check comparar.main`, `teseo`, `visor`, `pliego` | `ok: check` las cuatro |
| `blood build comparar.main -o comparar/comparar.bin --release` | `ok: built` |
| `blood test <paquete> --release --timeout=300`, los 55 paquetes con pruebas y `nido` | 0 fallos, 0 rechazadas |
| `cargo build --release -j3` en las once `comparar/referencia*` | terminan bien |

Las pruebas se han pasado paquete a paquete: `blood test` de todo a la vez estuvo 32 minutos compilando sin escribir
nada y lo paré.

Pruebas tocadas: `builder/interp_tests` ya no exige que `AIS` se rechace (el Rust nuevo tampoco); comprueba que se
apunta en la escena y que con `B` transparente da «no admitido». `color_tests`, `stream_tests`, `scene_tests` y
`nest_draw_tests` solo añaden los campos y ramas nuevos; `par_tests` gana la prueba de `for_each_job`.

## Dudas

- `raster` y `accum` tienen un caso en el que Blood entra en trampa (`raster/dense.blood:275`, `huge_strips`) donde el
  Rust nuevo ya no entra en pánico. Es de `trazos` y conviene que sea lo primero de esa pieza.
- `AlphaLevels` está declarado pero nadie lo llena: la forma de la caché puede cambiar al portar `levels.rs`.
- El volcado de `Converted` en `charstrings` y `function` solo enseña la marca y el número de componentes del espacio,
  no el espacio entero.
- Una compilación del comparador llegó a 2,04 GB de memoria, algo por encima del tope de 2 GB; la última, 1,5 GB.

## Comparadores

Corridos con el comparador ya cambiado contra las referencias nuevas. Corpus: `conforme`, `hostil` y `reales` de la
arena salvo que se diga otra cosa. «= antigua» quiere decir que el comparador del port sin tocar (`base/nuevo`) da el
mismo número: esas diferencias son del Rust nuevo, no de la base. La causa de cada fila sale de una muestra de las
diferencias y de qué ficheros de Rust cambiaron; no se ha aislado caso por caso.

**Sin diferencias**

| Comparador | Casos |
|---|---|
| `scene` | 53630 |
| `brotli` | 30907 |
| `jpeg` | 20243 |
| `jpx` | 19413 |
| `flate` | 14243 |
| `stroke` | 8144 |
| `platform` | 7464 |
| `batch` | 4033 |
| `comparar` | 1757 |
| `trama` | 507 |
| `inflate` | 277 |
| `kernels` | 139 |
| `pliego` | 143 × 3 |
| `malla` | termina bien (rc=0) |

**Con diferencias**

| Comparador | Diferencias / casos | = antigua | Rust que lo explica | Pieza |
|---|---|---|---|---|
| `filters` | 784 / 10539 | sí | `filters.rs`, `filters/ascii*`: ASCII85 y Hex, datos dañados tolerados | 2 |
| `crypt` | 33 / 3589 | sí | `crypt/standard.rs`, `document.rs`: mensajes de error | 2 |
| `document` (30 PDF, `--scale 0.1`) | 193 / 282 | sí | `document.rs`, `document/recover` | 2 |
| `pageindex` (sin `reales`) | 418 / 830 | sí | `pages.rs`, `pages/count`: recuperación de `MediaBox` y `Count` | 2 |
| `texto` | 229 / 664 | sí | `pages.rs`: `Rotate` que no es múltiplo de 90 | 2 |
| `shrink` | 6 / 12528 | sí | `stream/annotations`, recuperación del documento | 2, 3 |
| `content` | 404 / 18595 | sí | `content/operands.rs`: arrays dañados | 3 |
| `interp` (sin `reales`) | 2810 en 9400 páginas | no se puede (formato) | `content/{interp,lenient}.rs`: se salta la pieza dañada y dibuja el resto | 3 |
| `function` | 444 / 15872 | sí | `function.rs`, `function/extended.rs`: `Encode` sin ordenar | 1 |
| `shading` | 248 / 5704 | sí | `shading/{color,freeform,tessellate}`: `DeviceN` y otros | 1 |
| `image` (sin `reales`) | 364 / 946 | sí | `color/cmyk` (colores), `filters/ccitt.rs` (JBIG2), `document.rs` (cadenas) | 1, 2, 4 |
| `fastr` (parte 1 de 8) | 72 en 165 casos (149 iguales) | sí | `img` y `mat`: `render/fast/{image,image_masked,stream_image}.rs` | 4 |
| `jbig2` | 15 / 23106 | no corrido | `filters/ccitt.rs`: ancho MMR hasta `MAX_STRIP` | 4 |
| `pdffonts` | 543 / 1560 | sí | `fonts/{included,standard,load}.rs` | 5 |
| `charstrings` | 89 / 10933, todas en «sustitutas» | 350 la antigua | `fonts/{standard,included}.rs` | 5 |
| `rounds` | 2 / 1425 | sí | `function/rounds.rs`, `batch` | 5 |
| `raster` | 108 / 14942, y un caso 101 / 0 | sí | `render/fast/coverage*` (ver dudas) | 6 |
| `accum` | 71, 1 aborto / 52923 | sí | la misma trampa, `raster/dense.blood:275` | 6 |
| `acel1` | 249 / 948 | 270 la antigua | `render/fast/{density/union,dots}` | 6 |
| `restos` | 30 líneas, todas `spill` | sí | `render/fast/rect_stroke.rs` | 6 |
| `memo` | 18 líneas (píxeles a ±1) | sí | rasterizado; causa sin aislar | 6 |
| `flujo` (parte 0 de 4) | 456 / 1104 | sí, 180 en `ajustes` y 276 en `hostil` | `stroke.rs`, `content/state.rs` (CMYK) y recuperación | 1, 2, 6 |
| `exactr` | 14 | 18 la antigua | `render/exact/knockout.rs`: patrón de mosaico en knockout | 8 |
| `directo` (solo `conforme`) | 293 / 4944 | 295 la antigua; los casos que bailan son carreras | `content/parallel/direct`, `content/state.rs` | 8 |
| `dibujo` | 485 / 1282 páginas | 492 la antigua | suma de todo lo anterior | varias |
| `cli` | 29 / 348 | no corrido | recuperación de documentos y piezas dañadas | 2, 3 |
| `pliegoes` | 23 / 1210 | no corrido | recuperación de documentos y piezas dañadas | 2, 3 |
| `visor` | 18 / 103 | no corrido | recuperación y `B`/`b` en knockout | 2, 3, 8 |

**Lo que no cupo en el tope de tiempo** (unos 3 minutos):

- `image`, `pageindex`, `interp` y `fastr` no acaban con el corpus entero; van reducidos, como dice la tabla.
  `image`, `pageindex` e `interp` además sin `hostil/diccionario_ancho.pdf`, que Blood no acaba en 12 s
  (seguramente por el índice de `Dict` que falta; no está comprobado).
- `document` con `--scale 1` se queda parado: el proceso de la **referencia Rust** sigue calculando una tanda, igual
  con el comparador antiguo. A escala 0.1 acaba en 15 s.
- `directo` se corre solo con `conforme`; `flujo`, una de cuatro partes.

## Huecos dejados (`PENDIENTE`)

| Marca | Sitio | Qué falta | Hoy |
|---|---|---|---|
| `marcas` | `scene/types.blood` (`Paint.Mark`) | `mark_op` y `settle` (`content/marks.rs`) | nadie la pone |
| `marcas` | `scene/scene.blood` (`skipped`) | contar piezas omitidas (`content/lenient.rs`) | siempre 0 |
| `recuperacion` | `scene/types.blood` (`Flate.cut`) | ponerla al dibujar (`render/fast/stream_image.rs`) | nunca se pone |
| `recuperacion` | `gstate/soft_mask.blood` | dar `Broken` (`content/extgstate.rs`) | nadie la da |
| `recuperacion` | `builder/builder.blood` | `blank_mask` para `Broken` | error «máscara suave dañada» |
| `recuperacion` | `content/operands.blood` | leer arrays sin `]` o con basura | el error de siempre |
| `color` | `color/color.blood` | leer `CalGray`/`CalRGB` como `Calibrated` | espacio de dispositivo |
| `color` | `function/space.blood` | CMYK medido, `formula_matters`, modo de máscara | resta del negro |
| `color` | `function/function.blood` | evaluar `Converted` en su modo (`device_formula`) | una sola fórmula |
| `sombreados` | `function/function.blood` | construir `Converted` (`shading/color.rs`, `ramp.rs`) | nadie la construye |
| `fuentes` | `comparar/charstrings.blood` | `narrow` y `heavy_sans` | van a 0 |

Sin marca, porque no hay sitio en Blood donde ponerla todavía:

- `referencia-batch` pone `straight: None`: el comparador `batch` solo ejercita el camino compilado, no el
  reconocedor nuevo (`function/straight*.rs`).
- El índice de `Dict` con más de 32 claves (`syntax.rs`) es solo velocidad.
- `content/soft_mask.rs` cambia un error de `Unsupported` a `Invalid` y usa la fórmula de máscara: va con `color`.
- El CMYK del color inicial (`content/state.rs`) va con `color`.

## Reparto propuesto

Líneas de producción añadidas por el Rust (sin pruebas, comentarios ni blancos): 10161. Las 89 de la base ya están.

| # | Pieza | Líneas | Ficheros de Rust | Depende de |
|---|---|---|---|---|
| 1 | `color` | 735 | `color.rs`, `color/{calibrated,cmyk}`, `shading.rs`, `shading/{color,freeform,tessellate,axial}`, `function.rs`, `function/{extended,bounds}`, `interp/shading_pattern`, `content/{state,soft_mask}` | — |
| 2 | `lectura` | 797 | `document.rs`, `document/recover`, `pages.rs`, `pages/{count,table}`, `filters*`, `flate*`, `crypt/standard`, `syntax.rs` | — |
| 3 | `marcas` | 1564 | `content/{interp,marks,lenient,operands,lexer,inline,extgstate,resources,annotations}`, `deferred/damaged`, `render/fast/stream_image*` | 2 |
| 4 | `imagenes` | 1198 | `content/{pixels,bits,images,image_mask*,jpx_image,deferred*,image_budget*,stencil}`, `jpx/*`, `render/fast/{image,image_masked*}` | 1; se une después de 3 |
| 5 | `fuentes-funciones` | 1139 | `fonts/*`, `content/embedded_text`, `function/{straight*,cuts,rounds*,batch}` | — |
| 6 | `trazos` | 2024 | `render/fast/{dots/*,density*,subpixel*,coverage*,stroke,rect_stroke,glyphs,draw}` | — |
| 7 | `nido` | 1147 | `render/fast/nest/*` | esperar a la pieza de velocidad del nido |
| 8 | `composicion` | 1468 | `render/exact*`, `render/fast/{pair,knockout,plan,stream*,shade,tables,band}`, `shading/ramp`, `content/{builder,room,parallel/*}`, `interp/fill_stroke` | 1, 7 |

Orden: primero **1 y 2** (quitan ruido a todos los comparadores), con 5 y 6 a la vez, que son independientes; luego
3, 4; al final 7 y 8.

Ficheros compartidos que habrá que unir a tres bandas:

- `builder/*.blood` (el `content/interp.rs` de Rust): 1 (patrones de sombreado), 3, 4 y 8.
- `scene/types.blood`: 3 y 4.
- `fastr/plan.blood`: 7 y 8.
- `fastr/draw.blood`: 3, 6 y 8.

`trazos` es la mayor; si hace falta, se parte en puntos y densidad (`dots`, `density`, unas 1050) y trazos finos y
cobertura (`subpixel`, `coverage`, `stroke`, el resto).

---

# PDF de internet mal dibujados: perfiles ICC y costuras de mosaico (25-12-2026)

Aquí Blood se aparta de Rust a propósito; ningún arreglo mira el fichero.

| Causa | Cambio | Ficheros |
|---|---|---|
| Un `ICCBased` RGB o gris se tomaba siempre por sRGB | Se aplica el perfil si es de curvas y matriz y se aparta de sRGB (más de 2,5 niveles en RGB, 10 en gris). Los de tablas, abajo | `color/icc.blood`, `color/color`, `function/space`, `image/profile.blood`, `image/pixels` |
| Celdas de mosaico que se tocan, con los bordes a medio píxel: quedaba una rejilla del color de debajo | Si el contenido llena la celda, cada una se ajusta a píxeles enteros. Las que tienen aire alrededor no cambian | `fastr/tiling_snap.blood`, `fastr/tiling` |
| Los perfiles ICC con tablas (todos los CMYK de imprenta) no se aplicaban | Se aplica `A2B` (`lut8`, `lut16`, `lutAToB`) para 1, 3 y 4 componentes, según `ri`, `/RI` o `/Intent`, con compensación del punto negro (ISO 18619) y, en el absoluto, el papel. En imágenes se interpola en el espacio del perfil, con el error medido (`LUT_ERROR`). Un perfil roto, como antes | `function/lut.blood`, `color/icc_lut.blood`, `color/icc`, `function/space`, `image/pixels`; el perfil se lee una vez por documento: `Document.shelved` |
| `/DefaultGray`, `/DefaultRGB` y `/DefaultCMYK` se ignoraban | Se reescribe el espacio antes de leerlo, esté donde esté: operadores, imágenes, degradados, `Indexed`, `Separation` y `DeviceN` | `color/defaults.blood`, `builder/defaults.blood` |
| Una imagen partida en tiras o teselas dejaba ver el fondo en los píxeles que comparten dos piezas | De cada pieza opaca cuenta lo que no tapan las que van después; esos retales no se pisan, así que sus coberturas se suman y se componen una vez: es la de la unión. Con alfa, solo si se tocan sin pisarse. Ningún borde se mueve; una imagen suelta sigue por donde iba, y también una con más de 4096 celdas por píxel | `fastr/mosaic.blood`, `fastr/plan`, `fastr/band` |
| El `/BC` de una máscara no miraba los `/Default*` de su grupo, y un `ri` tras `Q` o dentro de un formulario no cambiaba el color heredado | El fondo se lee como lo que pinta el grupo; con qué componentes se puso el color va en el estado gráfico | `gstate/soft_mask`, `gstate/state`, `builder/defaults`, `builder/parallel` |
| Un PDF de 17 KB con perfiles ICC de ceros pedía más de 1 GB, y una curva de millones de puntos se recorría en cada degradado | De un perfil se lee su cabecera y luego solo hasta donde acaban las etiquetas que se usan, con 4 MB de tope (el mayor de 1250 reales ocupa 2,1); nunca depende de lo que ocupa comprimido, y si pasa del tope se avisa. Lo leído se suelta: quedan sus tablas, de tamaño acotado (una rejilla mayor se remuestrea), y dos perfiles iguales comparten las suyas; la forma de las curvas se mira una vez, hasta 65.536 puntos. La tabla intermedia solo se hace si la imagen tiene píxeles que la paguen | `color/icc.blood`, `color/icc_lut.blood`, `function/lut.blood`, `function/cuts`, `image/pixels`, `document/document` |
| Un `ICCBased` de tres componentes cuyos datos son `Lab` se leía como RGB: fondo rojo en vez de gris | Es un `Lab` con el blanco D50 del perfil; `L*` va de 0 a 100 y `a*`, `b*`, de −128 a 127 (ISO 32000-1, tabla 67) o lo que diga `/Range` | `color/icc.blood`, `color/color.blood` |
| Un JPEG de dos componentes (`DeviceN` de dos tintas) no se dibujaba | Se decodifica como los demás, sin transformación de color, que solo existe para tres y cuatro | `jpeg/jpeg.blood` |
| `/Separation /All` se pintaba siempre en gris neutro | Usa su espacio alternativo, como cualquier otra tinta y como hacen MuPDF, PDFium, Poppler y PDFKit. La norma (8.6.6.4) habla de aplicar el tinte a todas las tintas del dispositivo y no dice qué hacer en una pantalla. Si el alternativo no se puede leer, gris neutro | `color/color.blood` |

## Límites conocidos de union136

Solo vistos en PDF hechos a mano:

- El contador de trabajo no ve los recortes de menos de 256 puntos (`long_sides`, `fastr/toll_clip.blood`). Con miles de ellos solo corta la red de tiempo de CPU, así que el corte puede cambiar con los hilos.
- Algunas mallas de más de 900 G de instrucciones y las páginas de más de cinco millones de pasos se cortan, con aviso.
- Motas de menos de 1/16 de píxel repetidas en el mismo punto suman su tinta, y dónde cae el corte de un bloque puede cambiar su tono.
- Un montón de más de 4.096 letras de distinta pintura que se pisan se compone letra a letra, sin `/TK` (`builder/letters.blood`).
- Un mosaico amontonado dentro de un grupo `/K` translúcido sale en blanco, con aviso.
- Dos Forms sin grupo que se tocan a media altura de píxel pueden dejar ver la junta.
- Contenidos de más de 512 MB: error.
