# Cómo se porta Teseo a Blood

El port vale cuando da **exactamente la misma salida que Rust**: mismos bytes, mismos bits en los reales y mismos textos
de error. Blood 0.0.19; `export PATH="$HOME/.blood/bin:$PATH"`.

## Estructura

- Un paquete por pieza (`crypt/`, `jpeg/`…), con un espacio de nombres igual al paquete. No hay imports: se escribe `syntax.Obj`.
- Los comandos se lanzan desde esta carpeta: `blood check`, `blood test jpeg/jpeg_tests.blood`.
- Un paquete que toca `mem` declara `ffi: Ffi { symbols: [] }` y su dependencia `Dep { name: "mem", allow_ffi: true, .. }`.
  Sin las dos cosas el error sale en `mem`, no en tu paquete.
- Los comentarios de Rust se trasladan en español. Se portan también las pruebas.
- Un `///` va pegado a lo que documenta. Las funciones internas llevan `priv`.

## Memoria (`mem`)

- Lo que ya no cambia es `Copy` y está hecho de `[T]`: `Arc<[T]>` pasa a `[T]`; `Arc<T>` y `Box<T>`, a `[T]` de un elemento.
- Se construye en un `Vec` y se guarda con `a.keep(move v)`. Toda función que devuelve datos de la arena dice `from {}` y
  `needs { mem.Mem }`; la raíz escribe `provide { mem.Sys, std.Unsafe }`.
- Lo temporal o grande que se descarta es un `Vec` normal: la arena no libera nada hasta `close`.
- Un `struct` que se pasa como `mut` y devuelve trozos guarda `mem.Held<T>` y `mem.List<T>`, no `[T]` ni `Vec<T>`.

## Números

- `+ - * /` sobre reales no se fusionan: salen iguales que en Rust. `mul_add` es `x.fma(y, p)`.
- `sin cos tan exp ln pow atan2 hypot`…: siempre la libm del sistema, con `pub shareable extern service Libm`. Los de `std` dan otros bits.
- `min` y `max` de Rust: `geom.min` y `geom.max` (NaN y ceros con signo).
- Un índice fuera de rango o un desbordamiento **aborta**. Donde Rust usa `get`, `checked_*` o `wrapping_*`, aquí también.
- `{:.3}` es `push_f64_ties_even(x, 3)`.
- En release, Rust no comprueba los desbordamientos: da la vuelta. Si un dato hostil puede desbordar, usa `wrapping_*`.
- Orden de ordenación: `sort` estable e inestable no dan lo mismo en los empates.

## Velocidad

- Bucles calientes con `@overflow(wrap)` cuando esté demostrado que no desbordan.
- Se corta el trozo una vez y luego se usan índices constantes. No se presta una variable caliente como `mut`.
- Primero, idéntico; después, rápido.
- Blood no tiene `vqrdmulh`, `vminnm` ni `u16x8`: los bucles sobre arrays fijos suelen vectorizar bien.
- `round_ties_even` es aritmética escalar: en un bucle caliente, suma y resta 1,5·2^52 y cuida el signo del cero.
- Un `min` saturado en `i64` dentro del bucle impide `rshrn`: trata el desbordamiento en otro camino.

- `std.f64.min` y `max` son saltos escritos en Blood: no van más rápido que `geom.min`. `std.simd.f64x2.min` no trata los NaN ni el ±0 como Rust. Perfila con `blood build --symbols` y `sample`. Pon `@inline` en las funciones pequeñas de `geom`.
- El compilador puede ignorar `@inline` en bucles calientes, hasta en funciones de una línea: míralo con `--symbols` y `sample`, y usa `@inline(always)`.
- Compila Blood con `--lto full` y mide contra un Rust con LTO completo.
- `sort_unstable` de Rust es estable con pocos elementos: solo hay que copiar exactos la partición y el heapsort (hechos en `raster`).

## Lo que rechaza el compilador

- `blood check` no ve algunos errores de propiedad (`BorrowedReturn`, `LenderKilled`): salen en `test` o `build`. Compila pronto.
- `LenderKilled` al pasar `mut d.tablas` junto a otro campo de `d`: pasa los campos como parámetros sueltos, o saca uno con
  `std.mem.replace` y devuélvelo. Un `struct` que se pasa como `mut` no guarda el trozo de entrada: va aparte.
- `LenderKilled` al reunir en un `Vec` resultados recursivos con trozos: usa `mem.List`.
- Un cierre no se guarda en una variable ni en un `struct`: se pasa en cada llamada. Su tipo no puede nombrar un error concreto,
  solo `fails E`; si hace falta, devuelve `Result`. Un cierre no puede llamar a otro que falle.
- Un valor que toma prestada su entrada no se puede llamar con `mut` a través de un `trait`: usa sus métodos o un cierre.
- Una `priv fn T.m` solo se ve en su archivo.
- Al pasar un `enum` o `struct` local con trozos a una función `from {}`, usa `.clone()`.
- `Cache.get` y `Once.get` prestan la caché: para datos anidados guarda `mem.Held<T>`.
- `u64 << u32` no compila: el desplazamiento lleva el mismo tipo.
- `mut v[a..b]` vale como argumento, no en un `let`.
- Copias LZ77: `v.write_spare_u8(n, { mut w => w.copy_within(dist, n) })`.
- `@inline(always)` ayuda en las funciones pequeñas de decodificación. Una tabla grande se crea a ceros, no con otro valor.

- Los fallos de propiedad (`moved`, `borrowed`) solo salen en `blood build` y `blood test`: `blood check` limpio no basta.
- Un trozo de una variable local no cabe en una escena `mut`: va en la arena. `dash: []` se rechaza ahí; usa `a.zeroed<f64>(0)`.
- El reloj de una prueba: `provide { std.sys.Clock.Live }`.
- Lo que devuelve un constructor y va a un `Vec` se declara `from {}` y guarda `mem.Held<T>`, no un trozo; si no, `BorrowedReturn` sin decir dónde.
- El `{}` de un `f64` en Rust no lleva exponente ni `.0`: `pdf_out.push_display`, no `push_f64_shortest`. Un `f32` se lee con `std.num.parse_f32_bytes`.
- Un símbolo exportado para `--emit staticlib` va también en `ffi.symbols`. `available_parallelism` de Rust es `par.machine_threads()`.
- `let S { a, .. } = move s` libera ahí mismo lo que cae en `..`: nombra todo lo que aún mire otro hilo.
- `assert_eq` es `(etiqueta, obtenido, esperado)`. No compares un trozo `[u8]` con una lista literal en una prueba: salió falso con bytes iguales.
- Un struct con un `Vec<Mutex>` es `linear struct`, con un `close` que lo gasta. Una arena por bloque: `Arena.open_shards(1)`.
- Un paquete que depende de `gpu` no puede ser `staticlib` directamente: `cdylib`, o la copia que hace `teseo/build.sh`.
- `if x is .Some(v) { v.cambia() }` cambia una copia sin avisar; `match` lo rechaza. Así se quedaron sin efecto todos los gestos de la ventana.
- `LenderKilled` con `Obj` y `Dict`: no guardes el valor en una variable ni devuelvas el objeto desde dentro de un `if ... is .Some`. Usa `f()?.as_dict()` directo
  con `let ... else` y funciones cortas que devuelvan números. `blood check` puede dar por bueno lo que luego rechaza `blood test`.
- `par.Pool.warm_up` tarda unos 20 ms: en otro hilo, como Rust. `std.sys.Fs` no va en `provide`: viene con `std.sys.Host`.
- Un hilo que acaba en un trap marca su tubería como fallida y devuelve 1, nunca 0.
- Clasifica bytes con una tabla `[u8; 256]`: un `match` largo se convierte en una cadena de comparaciones.
- Para cambiar un campo de un struct con trozos prestados, haz otro con `..viejo`.
- Un comparador exige un mínimo de casos por camino: si no, puede acabar comparando casi solo páginas que no se dibujan.
- Lo grande que dura se construye directamente en la arena (`mem.Raw`): una arena no aprovecha los bloques que `malloc` ya soltó.
- Un comparador abre los documentos con un motor de inflado (`open_on`, `from_slice_on`): sin él no se prueban los caminos en paralelo.
- `region` es palabra reservada. Los nombres `priv` chocan entre archivos del mismo paquete.
- Una función C con argumentos variables (`open`) se declara con `...mode: i32`; si no, el modo llega con basura.
- Guarda `words(..)` en una variable antes de indexar atómicos y llamar a `load`.
- Un cierre con tipo `-> syntax.Obj from {}` obliga a copiar (`a.hold`) hasta el objeto que devuelve sin tocar.
- `BorrowedReturn` al devolver los `parms` de un elemento de una lista: copia las entradas con un `mem.List`.
- Un cierre con llaves al final no va en la cabecera de un `for`. Una prueba no puede llamarse como una función.
- No cambies el tamaño de la salida por cada símbolo: hazla crecer por bloques (LZW bajó de 2.673 a 1.631 millones de instrucciones).
- En `referencia`, para incluir una fuente con `pub(in crate::filters)`, el módulo raíz tiene que llamarse `filters`.
- Un cursor guarda solo la posición y recibe los datos en cada llamada: así no hay `LenderKilled`.
- `match try f() { .Ok(x) => … }` no se analiza: usa `try { } catch { }`. `std.slice.sort_by_key` es estable y admite tuplas.
- Para filtrar varias columnas a la vez, usa filas `[T; 16]` y no un trozo plano con paso: desaparecen las comprobaciones de límites.
- Un método que se llama desde otro archivo del paquete no puede ser `priv`: `blood check` da entonces errores confusos.
- Sin `Rc`: guarda lo compartido en una lista, apúntalo por índice y recórtala en un `errdefer`.
- `catch` no admite un patrón de struct para un error enum; `let .Ok(x) = try f() else { ... }` sí funciona.
- Una función que recibe un lector `mut` y devuelve trozos deja prestado el lector entero, aun con `from {}`: lee a datos propios y monta aparte.
- No hay structs de tupla ni bucles con etiqueta. Un `Vec` se presta con `view_of()`.
- No dejes un búfer grande en un `let` dentro de un bucle: sigue vivo en la vuelta siguiente. Pásalo con `move` a una función que lo gaste.
- Un struct con trozos leídos de un `Vec` o de un campo sigue prestado aun con `from {}`: guárdalos en un `mem.List`, cuyo `get` no presta.
- Un cierre que captura algo `mut` presta su resultado: mételo en una función que devuelva `a.hold(..).get()`.
- Un `Source` dentro de un struct que se devuelve se guarda como `[source.Source]`. Un `b"..."` que va a un `Vec<[u8]>` necesita `b"..."[..].clone()`.
- `provide { mem.Sys, .. }` solo vale en `main` o en una prueba: en otra función falla con `service_wiring`.
- Si un lector se pasa como `mut`, sus bytes van en otro parámetro. `to_u32()` y `to_u64()` de un negativo dan la vuelta, no abortan.
- `b"…"` con bytes ≥ 0x80 no es estático y no hay `@include_bytes`: una tabla binaria grande va en base64 (`font/liberation_data.blood`).
- Un cierre `from {}` no puede devolver su argumento. `push_hex(v, 16, …)` rellena hasta el ancho: en Rust es `{:016x}`.
- Ejecuta `blood check` además de `test` y `build`: solo él rechaza algunas funciones sin usar.
- No hay `u128`. `f64 %`, `.round()` y las conversiones de real a entero dan los mismos bits que Rust.
- La selección inestable (`select_nth_unstable`) se porta paso a paso, con su salida de emergencia: un trazo denso normal llega a ella.
- `assert` no lleva mensaje. El no bit a bit de enteros es `~`. No hay `std.u64.div_ceil`. Un enum o método `priv` solo se ve en su archivo.

## Hilos

- `mem.Arena.lock` da un cerrojo (`acquire`, `defer release`). Para compartir una forma: un tipo propio y una vista `Copy` guardada en la arena (`keep`).

- Los trabajos que usan la arena del documento van en `par.Pool` (hilos propios de 64 MiB), con `each`, `share`, `run` o `start`.
  El trabajo es una `@c_fn` obtenida por `@c_symbol`; el paquete declara su símbolo y `"@indirect"` en `ffi`.
  Hay ejemplos en `comparar/platform.blood`. `t.context<T>()` no comprueba el tipo.
- Los cálculos puros van en `par.map` y `par.for_each_job` (trozos que se escriben; su tamaño, de `par.job_len`). Un cierre paralelo no puede envolver al del llamador: pásalo tal cual.
- Agrupa los elementos pequeños: reclamarlos de uno en uno fue unas 40 veces más lento.
- `pool.guard` devuelve `false` si el trabajo falla con un trap, pero solo lo contiene dentro de una biblioteca, no en un ejecutable normal.
  Un trap deja envenenado cualquier `std.sync.Mutex` que tuviera cogido. Entre `start` y `join`, un trap del llamador no espera a los
  trabajos: no pongas en el contexto arrays de la pila.

## Cuándo está hecha una pieza

1. `blood check` y `blood test --release` pasan. En modo de desarrollo, las pruebas de datos dañados pueden pasar de 30 s.
2. Tiene un modo en `comparar/` y el mismo en `comparar/referencia/` (Rust), y `comparar.py` no ve diferencias con entradas
   reales, mutadas y generadas, incluidos los errores y los datos cortados.
3. Los modos de comparación leen muchos casos de un solo archivo y escriben tras cada uno: así un aborto señala su caso.
4. Se estropea algo a propósito y la comprobación lo ve.
- `LenderKilled` al guardar un struct local con nombre que lleva trozos (`let t = …; a.one(t)`): pasa el temporal, `t.clone()` o un elemento de la arena.
- `?` se rechaza en una llamada `fails E` cuyos cierres no pueden fallar.
- `const X: [str; N]` vale; `let b: [u8] = s` da los bytes, y para devolverlos, `a.hold(b).get()`. `std.num.parse_f64_bytes` pierde el signo de `-nan`.
- `min`, `max` o `clamp` de un real contra un cero constante puede perder el signo del cero en `--release` (y no en una prueba suelta).
  Si importa, compara los bits, como `color.zero_within`, y prueba con el binario compilado.
- Un resultado `from {}` queda prestado de cualquier vista local que se le pase: pasa una expresión temporal o hazlo en una función aparte.
- `par.Indirect` no se puede dar en el mismo bloque que `std.Unsafe`: `provide { std.Unsafe } { provide { par.Threads, par.Indirect } { … } }`.
- Despertar a todos los hilos con cada cambio sale caro: cada despertar coge dos cerrojos. Despierta a uno solo, y solo si queda trabajo que dar.
- Un valor `linear` vivo impide usar `?` y `assert`: guarda el fallo con `try f()`, ciérralo todo y después falla.
- Para meter y sacar un valor grande de un cerrojo, guárdalo en un `Vec` de un elemento y usa `try_pop`; `std.mem.replace` para un campo.
- `blood test --tsan` y `--guard` tardan minutos, y tocar el código los cancela: lánzalos en una copia de la carpeta.
- Una prueba que espera un trap solo se puede hacer en `trap/`, que se compila como biblioteca.
- No hay `const fn`, genéricos `<const N>` ni `fetch_max` atómico. Tras `let x = try f()`, usa `match move x`.
- Para devolver trozos de un struct sin prestarlo, guárdalos como `mem.Held`. Si lo que da un hilo cae en `BorrowedReturn`, mételo en una `mem.Cache`.
- El `provide` de cada función `@c_fn` de un hilo lleva todo lo de `document.Io`: un servicio nuevo ahí obliga a cambiarlas todas.
- `blood build comparar.main` necesita `-o`: el nombre de salida choca con la carpeta.
- Un struct local con trozos que se pasa a una función y luego se guarda da `LenderKilled`: guárdalo con `a.one(x)` y pasa `x[0]`.
- Un cierre que devuelve algo capturado, o el resultado de un `?` que no es un número, da `BorrowedReturn`: que llame a una función que lo construya.
- Para probar un error que solo sale al compilar, haz una prueba mínima en un archivo suelto: 8 s en vez de 3 minutos.
- En una prueba, `std.sys.Fs` sale de `provide { std.sys.Host }`.
- Un tipo que se pasa como `mut` y lleva trozos en algún sitio (también en un `Vec` o en la clave de un mapa) se da por prestado de todo lo que
  recibe en la misma llamada, y dos llamadas seguidas ya no compilan. Un struct grande que se va llenando, como `builder.Builder`, no debe
  llevar ninguno: van en `mem.List`, o en `mem.Held` si es uno solo, y las claves de caché en `builder.Index`.
- Quien lee algo con contexto (`Context`, `image.Ctx`) y lo guarda lo hace en una función aparte que toma el contexto **como parámetro** y da un
  `mem.Held`: `priv fn read_x(c: Context, …) -> mem.Held<X> { boxed(c.a, …) }`. Con el contexto en un local, `LenderKilled`, aunque diga `from {}`.
- Un método `mut` que también recibe datos con trozos los recibe como `mem.Held` o como posición en una lista (`form_at`, `xobject_at`), sacados
  a un local antes de la llamada: dentro de sus argumentos el constructor ya está cogido.
- Un parámetro `move` que lleva trozos no se puede devolver (`BorrowedReturn`); un local desmontado con `let S { a, b } = move s`, sí.
- `std.mem.replace(mut e.x, …)` ata el resultado a `e`: desmonta con `let E { a, b, .. } = move e`.
- `std.f32.round` llama a la biblioteca. Con valores no negativos, `to_u32()` y mirar si el resto es `>= 0.5`. `MutPtr.write_at` de byte en byte es lento: llena
  un `Vec<u8>` y cópialo de una vez. `std.simd.f32x4` no compara.
- Un `let image` dentro de un bucle vive hasta la vuelta siguiente y dobla la memoria: llévalo a una función.
- Dos `blood build` a la vez en la misma carpeta fallan. Para demostrar que una comparación detecta fallos, rompe también un texto de error.
- Los `priv const` de dos archivos de un paquete pueden chocar. `compare_exchange` da `(u64, bool)`.
- `std.ffi.Ptr.read` no se incrusta: fuera de los bucles más calientes. En ellos, `@overflow(wrap)` si los valores ya están acotados ahorra un 10 %.
- Donde Rust se fía de que el compilador vectorice, escribe `std.simd.f64x2`. Un aviso (callback) de Rust muy usado se cambia por un bucle propio, no por un `Vec`.
- Donde Rust usa `partition_point` sobre una lista que puede no estar ordenada, copia sus pasos exactos: otra búsqueda da otro índice.
- Una función `@inline` que recibe un cierre lo llama desde un solo sitio y lleva el mismo `@overflow` que quien la usa. `region` es palabra reservada.
- No hay `Vec.extend_from_slice` ni `slice_mut`: se pasa `mut v[a..b]`. Lo `priv` solo se ve en su archivo, tampoco desde las pruebas del paquete.
- `BorrowedReturn` al devolver datos de la arena desde una ayuda: constrúyelos donde se llaman y pásalos.
- El texto de error de Flate de Rust puede depender de los hilos: compara Blood con 1 hilo contra Rust con `TESEO_THREADS=1`.
- Una escena volcada con las imágenes ya descomprimidas no prueba `materialize`: vuélcalas comprimidas.
- `LenderKilled` al construir un modelo sobre una `Scene` local: guárdala en la arena (`a.one(s.freeze(a))` y `x[0]`). Sale solo cuando ya no hay errores de tipos.
- Un método `mut x` que devuelve una estructura con trozos la ata a `x`: hazlo función suelta. Un campo de trozo vacío es `a.keep(Vec.new())`, no `[]`.
- No se guardan cierres en estructuras: en las pruebas, funciones con nombre. Los nombres de ayudas chocan entre archivos del paquete: ponles prefijo.
- Antes de añadir una semilla a una comparación, cronométrala sola en Rust: algunas crecen sin medida.
- A una función `from {}` pásale una vista como `a.hold(x).get()`, no como local: si no, `LenderKilled` en quien llama. Sin `.expect` ni `panic`.
- Las escenas al azar llevan un tope de coste y cuentan los casos por rama: así se vio que ninguna daba una malla compacta.
- Para comprobar, compila con `--lto off`; para medir, con `--lto full`.
- Blood vectoriza bucles sobre arreglos fijos enteros (`[u32; 16]` por valor); pasar `u32` a `f32` uno a uno o guardar por índice en un `Vec` lo impide.
- `x.segments().next()` pide guardar antes `segments()`; `.None` en `Vec.filled`, un local con tipo; `MutPtr.from_raw`, `std.Unsafe`.
- Con un millón de trazos no guardes un `Option<RectStroke>` por operación: junta los hallados de cada tanda en una `mem.List`.
- Con el equipo compartido no uses `pkill` por nombre: mata solo tus PID.
- `sort_unstable_by` de Rust con pocos elementos de 8 bytes usa una red de comparaciones: los empates pueden salir en otro orden que con uno estable.
- `LenderKilled` y `BorrowedReturn` a veces salen solo en `blood build`, no en `blood check`. Pasar por separado los campos de la estructura evita algunos.
- Un cierre de `with {}` no puede mover un local capturado: intercámbialo. Un lector prestado (`OrderedReader`) no se guarda en una estructura.
- Al leer una página en flujo, una arena por tanda y copia lo que quede: con una sola, siguen vivas todas las escenas.
- No prestes el resultado de `?` guardado en una variable: `a.one(f()?)`. Un sombreado con trozos se guarda antes: `a.hold(a.one(x)).get()[0]`.
- Una función no puede devolver un `SceneBuf` que llenó con trozos de la arena: que lo tenga quien llama y lo pase `mut`.
- Mira la caja de descarte antes de llamar a una función que copia una estructura grande: quitó el 37 % de las instrucciones de un camino.
- `std.f32.min` cuesta unas 8 instrucciones; `if v < 1.0 { v } else { 1.0 }` da lo mismo, también con NaN.
- Cuenta las imágenes de un solo color de una comparación: coinciden sin probar nada. Para un plan B que ninguna escena alcanza, baja su tope en los dos.
- Con `v: Vec<Vec<[T; N]>>`, leer `v[i][j][k]` copia el arreglo entero cada vez: `let w = v[i]` y luego `w[j][k]`. Hacía a `sombra_type1` 2,3 veces más lento.
- Una estructura con un tramo cuyo elemento lleva tramos (`Substitute` con `[Faces]`) hace que otro paquete que solo la alcanza por su
  contexto dé `view_escapes` en una función que no ha cambiado. Se busca revirtiendo paquetes en copias, y se arregla con `mem.Held` en el campo.
- Un campo con trozos dentro de trozos deja prestado `..otra` (`LenderKilled`): guárdalo como `mem.Held<T>`. Un campo nuevo con valor por defecto no rompe a los demás.
- Añadir un campo a `GraphicsState`, aunque sea un `u8`, dio `LenderKilled` en `flujo.read_direct`, que lo llevaba por valor en `DirectSource.start`: ahora va en `mem.Held`.
  Para buscarlo, `blood build teseo --emit staticlib --opt 0` en copias tarda 40 s.
- `--emit staticlib` rechaza paquetes con opciones `Link` (`gpu` pide `-lobjc`): se construye una copia sin esa línea, con su propio almacén, no el del original.
- Solo una biblioteca contiene los traps. Tras uno, reabre lo que pueda tener un cerrojo cogido. Cada arena reserva 32 GiB de direcciones y caben unas 4.000.
- `std.text.from_utf8` falla con `std.Malformed`, no da `Option`. Un `main` no pide un servicio con parámetros `@ptr`: lo da dentro, bajo `std.Unsafe`. `needs` va antes de `fails`.
- Lo que no lee el documento, `builder.Fonts.open` incluido, va antes de poner el reloj de `abrir`.
- Un cierre que se pasa a una función con hilos no puede capturar `mem.Sys`: usa un lector con `next` y `close` en vez de un aviso.
- `BorrowedReturn … std.Vec.push` sin sitio: es un `push` de una estructura con trozos; escribe `v = [x]` y búscalo con una prueba por función.
- Pasar `mut` en la misma llamada una estructura con trozos y un lector los ata (`LenderKilled`): separa la parte sin trozos o saca el campo con `std.mem.replace`.
- `"$enum"` escribe `Tipo.Caso`: usa `match` si el texto se compara con Rust. Dos `blood build` a la vez en la misma carpeta fallan.
- En una comparación, un caso saltado sin motivo cuenta como fallo.
- Al unir piezas, `refused` en `blood test` es una prueba que ni compila: suele faltarle un servicio nuevo en su `provide`.
- El cierre de `Mutex.with` no puede mover datos con trozos hacia fuera ni hacia dentro: guarda direcciones.
- Un `if/else` que da un campo o el resultado de una llamada necesita `.clone()` o una `mem.List`.
- Un patrón doble sobre un valor movido (`.Ok(.Some(x))`) falla dentro de un bucle: una función aparte que lo tome con `move`.
- Lo que va como `mut`, también delante del punto, tiene que tener nombre: ata antes `into_inner(move m)`.
- Una entrada `@c_fn` consigue `std.sys.Fs` con `std.sys.Host`. `blood test --tsan` en un archivo de pruebas tarda 35 s.
- `x.as_dict()` sobre un local da `LenderKilled`: `x.clone().as_dict()`, y las entradas con `a.hold`.
- Si Rust guarda algo por puntero, no lo cambies por un resumen del contenido en cada uso: recuerda la elección por su dueño y su nombre.
- Un programa de comparación libera lo que va dando tan a menudo como Rust, o agota la arena sin que la pieza tenga la culpa.
- Si falta un servicio en `needs`, a veces sale como `LenderKilled`: escribe el lote entero (`needs { Io }`).
- Una función no puede devolver un literal de bytes como `[u8]`, ni con `from {}`: que dé un `Vec` con `.clone()`.
- Un número de cien cifras dentro de un diccionario compartido lo inutiliza entero: en un PDF de prueba, cada rareza va en su objeto.
- Una función no puede devolver la vista de un local vacío: que quien llama pase un `Vec`.
- Da tiempo de sobra en las comparaciones: con el equipo cargado, 30 s parecen un cuelgue. Igual en las pruebas: `blood test --release --timeout=180`.
- Una ayuda `@inline(always)` que recibe un cierre necesita el mismo `@overflow` que quien la llama.
- Para devolver datos de la arena desde una función que puede fallar, mételos en una `mem.List` y devuelve `get(0)`.
- Para probar signos y umbrales, inventa casos donde el último bit decida la salida: los puntos al azar no llegan.
- Un parámetro que se queda con el valor es `move x: T`, y `fails` va detrás de `needs`. Un error `enum` se captura con `_` o una variante.
- Una vista tomada dentro de `if x is .Some(v)` no sale del bloque: ata antes un `Vec` propio. Trozo vacío: `v.view_of()[0..0]`.
- Una función que recibe un lector `mut` y devuelve algo con `[Function]` deja prestado el lector aun con `from {}`: usa `Arena.hold` y `Held.get`.
- A un constructor `from {}` pásale `a.keep(move v)`, no `v.view_of()`.
- `str` no es `Copy`: un error no cruza de hilo. Repite la fila que falló en el hilo que llama.
- Un búfer que se reutiliza se pone a cero con `std.slice.fill`, no con un bucle de `push` (de 1,79 a 1,41 veces Rust en una página).

## Enchufes entre piezas

- `crypt`: `d.stream(stream, raw, crypt_parms)` recibe un cierre con los `/DecodeParms` del filtro `Crypt`; `document` lo conecta con `filters`.
- `flate`: `Decoder.new(entrada)` con `read` y `read_exact`; `WindowDecoder` recibe `fetch: (u64, mut [u8]) -> Result<u64, error.Error>` en cada llamada.
- `inflate` (Flate en paralelo): `let e = inflate.Engine.open(pool)`, `let fl = e.flate()` y, al final, `e.close()`. `fl` es `Copy` y se pasa a todos;
  `inflate.Flate.none()` va siempre en serie. `fl.inflate(datos, tamaño)`, `fl.inflate_limited(datos, tamaño, tope)`, `fl.chunks(datos, entrada, ctx)`
  (también `chunks_bounded` y `chunks_windowed`) y `fl.ordered(datos)`, que da un lector `linear` con `next_slice`, `read` y `close`.
  Las funciones piden `needs { inflate.Io }`. Si los datos son de un archivo proyectado, `fl.over([src])` hace que los hilos lo lean por ventanas y la
  memoria no crezca; antes de cerrar el archivo, `fl.forget_file()`. `fl.clear_pools()` suelta los búferes, como en Rust.
- `filters.decode_on(fl, cadena, datos, tope)` reparte los flujos de 8 MiB o más; `filters.decode` va en serie. `filters.inflate_predicted(fl, …)` deshace
  el predictor mientras infla y pide además `filters.PredictorJobs`.
- `jpeg`: `Decoder.new(datos)`, y `decode(transform, sink)` entrega cada fila mientras decodifica.
- `source`: `Source.open(a, ruta)`, y `offset_of(trozo)` sustituye al `backing_of` global.
- `filters`: `filters.parse(a, dict) { x => deref }` da la cadena.
- `jbig2`: `jbig2.decode(datos, globales, tope)`; ya conectado en `filters`.
- `ccitt`: paquete aparte, con `decode_mmr` para `jbig2`.
- `libm`: `Libm`, `powi` y `powif`. Si Rust pide `sin` y `cos` del mismo valor, usa `Libm.sincos`: con un NaN negativo no dan lo mismo por separado.
- `kernels`: `F4` usa `add`, `sub` y `mul` (no hay operadores). Copia las constantes con un script: un dígito mal solo lo vio la comparación.
- `gpu`: `gpu.Gpu` es `linear`, quien la abre la cierra. `gpu.disabled()` lee `TESEO_GPU` y se pregunta antes de abrirla.
- `jpx`: `jpx.decode(pool, datos, want)` pide `std.tasks.Tasks`; la raíz escribe `provide { std.tasks.PoolTasks }`.
- `scene`: `SceneBuf` se construye con `Vec` propios y `freeze(a)` da una `Scene` que leen todos los hilos. Para unir escenas, añade a sus `Vec` y suma
  a cada id lo que ya había; `matrices[0]` no se cambia. `Group` vive en `scene`.
- `function`: `Function.parse(a, obj, { x => deref }, { stream, cap => leer })`; `eval` da el valor de referencia y `eval_on` reutiliza la pila. `Function` es `Copy`.
  El motor por lotes se conecta al principio de `function.blood`; `Program`, `run_code` y `finish_type4` son públicos para él.
- `shading`: `Shading.parse(doc, a, obj)`, `parse_within(.., sitio)` diezma lo que no cabe, `color_at`, `colors_at`, y `vertices` en tres almacenes.
- `batch`: `BatchFunction.new(a, f)` (o `.fast`), `eval_flat(x0 y0 x1 y1…, mut out)`, `mandelbrot_plan`, `is_escape_iteration`, `is_costly`. Los sombreados
  ya lo usan: `colors_at(s, b, puntos, mut out)`. Con un cifrado por rondas, `is_cell_cipher` es cierto y
  `precompute(pool, píxeles, hilos)` calcula la tabla de celdas; quien dibuje lo llama antes, con `needs { batch.Precompute }` y la raíz
  `provide { std.Unsafe } { provide { mem.Sys, par.Threads, par.Indirect, gpu.Metal, batch.TableSys } { .. } }`.
- `blend`: los 16 modos de mezcla, para los dos renderizadores. `exact`: `FillShape`, `BoxIndex` y `MeshShape`.
- `pliego_motor`: el motor de imagen de Pliego; `restore_page(..)`, o `analyze_page`, `register` y `restore` para un libro. Pide `pliego_motor.Engine`.
- `surface`: `View`, `Image` con `write_ppm`, `Options` y `Mode`. `exactr.render(pool, fl, escena, vista, surface.Options.exact(muestras, semilla))`: la raíz da
  `exactr.Jobs`, `filters.PredictorJobs`, `inflate.Sys`, `source.Sys`, `par.Threads` y `par.Indirect`. De un PDF a su dibujo, entero: `comparar/dibujo.blood`.
  `view.View` y `surface.View` son lo mismo por duplicado; hay que dejar uno al unir el renderizador rápido. `comparar/scenedump.blood` lee escenas volcadas por Rust (formato en `referencia/src/dump.rs`).
- `blend`: los 16 modos de mezcla, para los dos renderizadores. `exact`: `FillShape`, `BoxIndex` y `MeshShape`.
- `document`: `Document.open_on(keep, fl, ruta)` usa los hilos de `fl`; `Document.open(keep, ruta)` va en serie. `d.flate()` da el `fl`; cada lectura recibe la arena donde vive su resultado, así que una arena por página se puede cerrar.
  Raíz: `provide { std.Unsafe } { provide { mem.Sys, source.Sys, document.Heap, inflate.Sys, par.Threads, par.Indirect } { … } }`; las funciones piden `needs { document.Io }`. Los object streams van en memoria aparte.
- `pages`: `PageTree.open(d, keep, pool)`, que pide `pages.Open` (la raíz da también `pages.Jobs`), y `tree.page(d, a, n)`, con `scene.Group`.
- `content`: `Lexer` guarda posiciones y recibe los trozos en cada llamada: `lex.next_common(chunks)`. Los operandos son `Span`; `stack.bytes(chunks)` da el texto.
  `content.read(a, resto, resolver)` lee una imagen en línea. `is_known_operator` ya está aquí.
- `font`: `TrueTypeFont.parse(a, a.keep(datos))`, `outline(gid)`, `Builtin.load(a)`, `embolden` y `place`. `bytes.blood` servirá también para CFF y Type 1.
  `CffFont.parse` + `run_type2(f, gid, f.font_matrix(gid))`, `Type1Font.parse` + `run_type1(t, gid, t.matrix)`, `ToUnicode.parse(a, cmap)`,
  `StandardFonts.load(a)` → `Face.classify` → `Substitute.prepare(..)`. Tablas generadas con `font/gen_tables.py`.
- `pdffonts`: un `Shared.open(a)` por proceso y un `Loader.new(a, d, shared)` por documento; `loader.load(dict, subtipo)` y, si no da nada,
  `loader.substitute(dict)`. `font.show(bytes)`, `outline(gid)`, `is_vertical` y `lost`. `loader.release()` solo al soltar la escena que usa sus fuentes.
  `FormResources` ya está aquí para el constructor. Las funciones piden `pdffonts.Io`.
- `raster`: un `Rasterizer`, una `Coverage` y sus líneas por hilo. `raster.flatten(trazado, matriz, recorte, mut lineas)` y
  `ras.fill_shape(lineas, par_impar, recorte, mut cov)`, que ya lleva el acumulador. `CoverageCache.new(sal)`: una por hilo; `cache.fill(..)` lo hace todo.
- `faststroke`: `stroker.stroke(trazado, estilo, matriz, recorte, mut lineas)` da el `Tone`; después `ras.fill` (no `fill_shape`), siempre sin par-impar,
  con la opacidad por `tone.alpha`. En `referencia`, los módulos de `src/render` van todos en el mismo `mod render`.
- `values`: lectores sueltos de `resources.rs` (`get_optional`, `as_number`…). `color`: `Space.parse(d, a, obj)` y `space.to_rgb(valores)`.
- `gstate`: `OptionalContent.load`, `parse_soft_mask`, estado gráfico y `MeshBudget.take(d, a, obj, leído)`, ya conectado con `shading`.
- Máscaras de una imagen: `image/{mask,matte}.blood`. Quien lea varios tramos a la vez da a cada uno sus pesos, `image.Ctx { last: image.LastWeights.open(), ..c }`,
  y los cierra con `last.close(store)`; sin eso, comparten los del almacén. Un `ImageAlpha` que pueda ir con un color de un píxel (`/SMask`, `/Mask`, plantillas) lleva
  `store.levels(ancho, alto)`, no `AlphaLevels.none()`: con `none()` se dibuja la máscara entera, que redondea distinto. `comparar/mascaras.py` lo compara todo.
- `image`: un `Store` por página, que se cierra con ella, y `Ctx { d, a, store, pool }`; `image_size`, `parse_mask`, `decode_image`, `jpx_picture`,
  `stencil_path`. Rust se compara con `referencia-image`, otro programa que compila el árbol entero para llegar a lo privado.
- `builder`: de una página a su `Scene`. Una `builder.Fonts.open(keep)` por proceso; por página, una arena, un `image.Store` y
  `builder.Context { d, a, store, pool, fonts }`. `builder.build_scene_for(c, page, view.View.new(page, lado))` lee las imágenes al tamaño al que se
  dibujan y `builder.build_scene(c, page)`, enteras; `builder.adds_ink(c, page)` dice si hay anotaciones que pintar. Dan un `mem.Held<scene.Scene>`:
  `.get()[0]` es la escena, que vive hasta cerrar la arena y el almacén. La raíz provee además `libm.Libm` y `std.tasks.PoolTasks`.
  Con 2 MiB de contenido y más de un hilo se corta sola en trozos (`builder/{cuts,spec,parallel,merge}.blood`) y numera las tablas como Rust en paralelo.
  `builder.build_scene_with_options` fuerza el tamaño del trozo. La raíz provee además `builder.Jobs`.
- `texto`: `texto.Shared.new(a, pdffonts.Shared.open(a))` una vez, en la arena del documento; por página, `texto.page_text(arena, d, shared, page)`,
  `text.text()` y `texto.search(arena, text, "canon")`. Lo hallado vive en la arena que se le da: quien busque muchas veces usa una que cierre.
- `fastr`: `fastr.render(tools, escena, vista)`, con `fastr.Tools { pool, fl, builtin, gpu: !gpu.disabled() }`; `Tools.of(pool)` basta en una prueba.
  La raíz da lo de `exactr` más `gpu.Metal`, `batch.TableSys` y `fastr.Jobs`. Cada atajo sin portar es una función de `fastr/seams.blood` que contesta `.None`,
  en el orden de Rust; al portarlo se cambia solo esa función. `comparar/fastr.py` dice qué camino toma Rust en cada caso y cuáles siguen pendientes.
- `mandel.try_render(pool, a, escena, vista)`, `density.recognize(pool, escena, vista)` y luego `d.render(pool, a)`, ya conectados en `fastr/seams.blood`.
  `dots.render(pool, fl, a, crudos, vista)` lo llama `flujo`: páginas con 32 MB o más de contenido y sin grupo.
- `hatch.render` (tramas de líneas) e imágenes en flujo (`fastr/{stream_image,reduce,materialize,footprint}.blood`), conectadas en `fastr/seams.blood`.
  `fastr/over.blood` (`render_over`: dibujar sobre otra imagen) pinta el final que deja el lector directo.
- `nido` (mosaicos anidados): el modelo se construye en `fastr/plan.blood` (`prepare`) y lo pinta `fastr/nest_paint.blood`. `node_weights` recibe el modelo.
- Mallas: `fastr/mesh.blood` es el pintor general y `fastr/mesh_page.blood`, la página entera acelerada. Para `layers`:
  `recognize_meshes(a, escena, .Some(ops), vista)` y luego `página.draw_over(r, debajo)`; `.None` manda al camino general.
- Marcas menores que un píxel (`fastr/subpixel*.blood`): `StreamBands` ya está para `stream`, aún sin quien la llame; falta `use_fonts` y la rejilla compacta.
- `shrink` (recortes que encogen): la escena ya hecha pasa por `fastr/seams.blood`; para leer en flujo, `shrinkstream.render_page_streaming` va antes de
  `builder.build_scene_for`; lo llama `teseo/page.blood`. `builder/{cutter,stream}.blood` cortan el contenido mientras se infla. Con 32 MB o más da `.None`.
- `memo` (grupos repetidos y pirámides): paquete propio, conectado con `fastr/memo_seam.blood`. `comparar memo` deja vacío el camino general, que ahí tarda minutos.
- Para la página en flujo: `FontStore` (`fastr/font_glyphs.blood`), `GlyphTables.all_winansi` y `with_fonts`, `GridSpill` y `band_rects` (`fastr/rect_stroke.blood`),
  `simple_op_box`. `fastr.warm_up` la llama el programa. `Pool.kept` son tres palabras que duran lo que el pool: aquí no hay variables globales.
- Capas (`fastr/layers.blood`): prueban cada atajo sobre un tramo de las operaciones de la raíz y pintan lo demás encima o debajo. Un núcleo de recortes
  sale de `shrink.recognize_ops` y se dibuja con `Shrink.render` o `render_over`. `comparar/fastr.py --capas` compara solo estas páginas (600; 20.000 con `--todo`).
  Las capas no llaman a `fastr/over.blood`.
- **Lectura en flujo** (`flujo`): `flujo.stream_page(c, page, vista, kit)` antes de `builder.build_scene_for`; `kit` sale de `flujo.warm_up` y dura más que las páginas. Desde 32 MB
  comprimidos dibuja mientras infla (`dots`, el lector directo y el general, en `flujo/stream.blood`) y desde 4 MB prueba `shrinkstream`. Los bloques salen de `builder.BlockReader`, o de
  `builder.BlockFeed` para el directo, y la cola común es `builder/pipeline.blood`. La raíz da además `dots.Heap`, `directo.Jobs` y `flujo.Jobs`. El trazado abierto entre bloques es `builder.OpenPath`. `comparar/flujo.py` lo compara.
  Quien interpreta un bloque también lo mide y lo reparte en bandas (`fastr.Measurer`, en `fastr/measure.blood`: ahí y no en `flujo` porque lo llama `directo`); la entrega solo completa
  lo que depende del trazado abierto. `fastr/tables.blood` reparte entre los sombreados de la página las tablas calculadas de antemano. `--solo medidas` y `--solo tablas` los comparan.
- **Visor** (`visor`): `visor/build.sh SALIDA` deja `teseo-visor`; `VISOR_LTO=off` para probar deprisa. La ventana es `visor/host.m` (AppKit) o, en Linux,
  `visor/host_linux.c` (GTK 4.14 o más; sin GTK solo hay modo sin ventana). `visor/paginas.h` guarda por dónde iba cada documento, que Rust no hace. Tampoco hace
  la barra de botones, el índice y los avisos de Linux (`visor/botones.h`), los enlaces y el título (`visor/extras.blood`), la selección (`visor/select.blood`),
  la página entera y el modo noche. La ventana los recibe por `Host.tell`; en macOS vale 0 y de lo nuevo solo quedan los atajos que decide Blood. `comparar/visor.py` compara guiones, capturas (`--shot`) y bancos, y se niega a correr nada que abra una ventana. `host_test.sh SALIDA` prueba los
  gestos de AppKit y `trap_test.sh SALIDA PDF`, que un trap se quede en su azulejo.
- **El programa**: `teseo/build.sh SALIDA` deja `teseo` y `teseo-verify`. `comparar/cli.py [--todo] SALIDA CARPETA_RELEASE_DE_RUST` los compara; `--trampa`
  prueba que una página que revienta no tumba a las demás.
- **Pliego**: `pliegoes` es la biblioteca (entrada, JPEG, PDF e informe) y `pliego`, el programa. `pliego/build.sh SALIDA` deja `pliego`. `comparar/pliegoes.py [--todo]
  SALIDA/pliego CARPETA_RELEASE_DE_RUST --modos COMPARAR REFERENCIA` los compara; antes, en `pliego/`, `cargo build --release --bin pliego` y `cargo build --release -p pliego-motor --example sintetico`.
- `directo` (intérprete directo de páginas enormes): `directo.stream_direct(fuente, intérpretes, estante)` da un `DirectReader`; `next(mut hueco, mut abierto)` hasta
  `false`, `close()` da `Outcome { end, tail, redone }` y cada trozo se devuelve con `release(estante)`. De dónde salen los bloques solo lo sabe `produce` en
  `directo/direct.blood`. Depende de `builder` y `fastr`: quien lo llame va fuera de `fastr`.
- `par`: `Signal.wait` gira antes de dormir y es para entregas; donde Rust usaba una condición corriente, `Signal.park`.
- `view`: `View.new(page, lado)`, `page_to_pixel` y `page_size_pt`.

## Donde Blood no copia a Rust

A propósito, por acercarse más al PDF. `comparar` da diferencias en estos casos, y no son un fallo:

- `hatch`, tramas de franjas de un píxel o más (`center.blood`, `weave.blood`): cada píxel mezcla las franjas que lo tocan por su área. Rust toma la que contiene su centro.
- `memo`, cadenas con texturas leídas en un punto por píxel (`full_stack` en `lod_fit.blood`): el nivel más alto también va en textura. Rust lo compone en el centro de cada píxel.

## Pendiente

- `image`: un plano decodificado vive hasta cerrar el `Store` aunque ya no se use; falta probar el `Store` desde varios hilos.
- `builder`: `render_page_streaming`, `render_shrink_streaming` y `parallel/direct`. En `contenidos_miles` usa 281 MB contra 62 de Rust, y en `motas_colores` 251 contra 118.
  Fallos de Rust al cortar en trozos: un sombreado puesto en un trozo y usado en otro que se rehace se sale de rango (`shading_pattern.rs:99`; Blood dibuja
  como en serie); un `d1` suelto quita el color solo hasta el fin del trozo, y un recorte de texto (`Tr` 4 a 7) se pierde si el trozo acaba antes del `ET` (Blood copia los dos).
  Los mapas de `std` no se defienden de claves elegidas para chocar, como sí hace el `HashMap` de Rust.
- `document`: `image_masks` (`MaskCache`) lo sustituye el `image.Store` de cada página: una máscara que comparten dos páginas se lee dos veces. Un solo objeto de más de 1 GiB agotaría la arena.
- `pages`: fallos de Rust que Blood repite, en árboles de más de 4096 páginas o 128 object streams (`pages/index.rs`): el índice de cadena no ve un
  `/Rot#61te` o `/MediaB#6Fx` escapado (PDF válido), aplica `/Rotate` y `/MediaBox` que están en un diccionario interior, comentario o cadena, y da
  la vuelta a los números de más de 64 bits. Ejemplos en `.notas/pageindex-rust-bugs`. Hay que arreglarlos en los dos.
- `jpx`: con varios hilos tarda más que Rust (hasta 1,8 veces) con casi la misma CPU; falta saber por qué. Medir con el equipo libre.
- `scene`: la validación en paralelo de `Scene::validate`.
- `faststroke`: un trazo de 64 px con guiones finísimos hace 137 millones de segmentos (unos 2 GB), igual en Rust: un PDF hostil puede aprovecharlo.
- `exactr`: entre 1,23 y 1,52 veces las instrucciones de Rust. Infla las imágenes Flate en serie si recibe `inflate.Flate.none()`.
  No construye la rejilla de puntos de los trazos, que solo usa el modo rápido: Rust gasta hasta 6,7 GB en ella y Blood, 420 MB.
- Fallos de Rust que Blood repite: un trazo fino con guiones `[1e-300 0.65]` sobre una línea de 1e300 no acaba nunca; un trazo cuya caja se anula
  o desborda aborta al consultarlo; un relleno par-impar con una fila enorme
  aborta en `coverage.rs:1527` (basta una cúbica gigante); `point_covered` sin rejilla no vacía `out`. Hay que arreglarlos en los dos.
- `batch`: fallos de Rust. `{ cvi sin }` con `batch_fast()` aborta (`kernels.rs:35`), y Blood también. `template_expr` de Rust crece sin medida: con 22
  `dup mul` y 4 pasos gasta 12.000 millones de instrucciones y 810 MB; Blood, 21 millones y 1 MB, con la misma salida.
- `Dict::insert` de Rust tarda minutos con un diccionario de 400.000 claves (`hostil/diccionario_ancho.pdf`).
- `pliego_motor`: con todos los hilos, restaurar una página de 2550×3300 usa 222 MB frente a 193 de Rust; falta saber por qué. Fallo de Rust que Blood
  repite: `projection.rs:214` lee fuera con una página de 1 píxel de alto y esquinas NaN.
- `jbig2`: con datos hostiles, diccionarios de patrones y tablas usan hasta 1,6 veces la memoria o las instrucciones de Rust.
- `kernels`: rondas, `sin_block`/`cos_block` y el recorte de `F4` ejecutan entre 1,4 y 2,3 veces las instrucciones de Rust. Medir cuando dibujen.
  En las rondas la causa es que no hay `SQRDMULH`: `smull`, `smull2`, `rshrn` y `rshrn2` por cada uno (la tabla del Enigma, sin GPU, 1,8 veces).
  `std.simd.i32x4` no multiplica y un `extern` a `llvm.aarch64.neon.sqrdmulh.v4i32` no baja (`unsupported effects`); con escalares, sí.
- Las pruebas no pueden tener `std.sys.Env` (ni pedirlo ni darlo): el entorno se lee en una función de fuera y lo de dentro recibe el valor.
- La entrada `@c_fn` de un hilo no puede dar `std.sys.Env`; `blood check` no lo ve, falla `blood build` (`unsupported construct: provide`).
- Un hilo creado con `pthread_create` no libera al acabar la caché de bloques de Blood (unos 3 KB por hilo).
- Imágenes en flujo: entre 0,97 y 1,16 veces las instrucciones de Rust, y unas 1,4 si varias superan juntas el tope de memoria (copia a la arena).
  `fastr/footprint.blood` repite la lógica de `builder/footprint.blood` sobre otro tipo de escena.
- `nido`: 1,24 veces las instrucciones de Rust a 992 px y 1,75 a 1600, sobre todo en `Band.run`. El modelo vive en la arena: un PDF hostil puede agotarla.
- Mallas: `singularidad_malla.pdf` tarda como en Rust, con un 15 % más de instrucciones usando todos los hilos: inflar en paralelo cuesta 1,39 G más que en serie, y en
  Rust 0,55 G; la causa parece estar en `inflate`. Ocupa 139 MB contra 124.
- Marcas menores que un píxel: 0,80 veces las instrucciones de Rust en `motas_colores` y 1,17 en `contenidos_miles`. Una vista altísima con muchísimos trazos
  rectangulares puede agotar la arena; sin probar.
- `shrink`: `perf_paths_clips` gasta 1,10 G instrucciones contra 0,79 de Rust, sin mirar por qué. Los flujos de 16 MB o más se inflan en serie.
  La guarda que conserva la arena si un guion, color o fuente pasa al bloque siguiente se dedujo leyendo: ninguna prueba falla sin ella.
- Visor: en macOS, sin probar con teclado, ratón, trackpad, menús ni arrastre de verdad; las teclas no se comparan con Rust, porque `app.rs` va atado a `winit`. En Linux solo falta probar el pellizco; `host.m` no se ha compilado desde que guarda el sitio de cada documento.
  El banco entero de un documento pequeño gasta 55 G instrucciones contra 36 G de Rust, sin mirar por qué. Fallo de Rust que Blood repite: un rectángulo que empieza
  a la derecha del lienzo en la última fila aborta (`hud.rs:87`); sale con `--shot` de una página rota, `--size 200x150 --sf 3`.
- Pliego: con un argumento que no es UTF-8, o `-h` hacia una tubería rota, los dos salen con 101, pero el texto del fallo no es el de Rust. En Linux, sin probar.
- Capas: entre 1,07 y 1,11 veces las instrucciones de Rust.
- `flujo`: `abismo` gasta 1,29 veces las instrucciones de Rust, sobre todo al dibujar las bandas (`SubWorker.draw_op`, `label_pieces`). Una página de 33 MB con final
  usa 213 MB contra 163, sin saber por qué. El visor no calienta las letras: cada azulejo en flujo prepara las suyas.
  Si un intérprete muere, la página vuelve al camino general; en Rust el pánico sube. Si muere el hilo que llama dentro de una biblioteca, los suyos se quedan esperando.
  Construir la escena entera de `abismo` ocupa 1.233 MB contra 666 con 8 hilos.
- `mem`: un tramo lleno (1 GiB por hilo) sigue en los libres, y un bloque que no cabe en ninguno tiene su propia reserva. Falta repetir la página de 27 millones de
  caracteres de `texto`.
- `memo`: 1,24 veces las instrucciones de Rust en el fractal y 1,18 en el infinito. Quizá Rust aborte en `template_prefix` con una plantilla de más de 16
  operaciones cuyas texturas no caben (leído, sin probar); Blood, igual.
- `directo`: con hilos, un 8 % más de instrucciones que Rust, por el inflado en paralelo; en serie, menos que Rust. `directo/pipe.blood` copia la tubería de la
  lectura en flujo: al unirlas, que quede una. Topes propios: 1.048.576 fuentes y 1.024 espacios de color.
- `texto`: una página de más de unos 27 millones de caracteres no cabe en la arena de 1 GiB (Rust sí la devuelve). Falta portar las pruebas que miran la tinta.
  Con una `/Font` indirecta de 600 fuentes directas y 20.000 `Tf`, Rust tarda 119 s: la vuelve a leer en cada `Tf`.
- `gpu`: cada tabla de celdas deja sin liberar unos 3 KB, la caché de su hilo suelto.
- `inflate`: su reparto se ha medido solo con el equipo cargado; falta comparar los tiempos reales con Rust con el equipo libre.
- `platform`: el programa final tiene que llamar a `warm_up`, `rouse` y `rouse_and_wait`; hasta entonces `despertar_medido_us` sale 0. Falta el retraso de
  prueba `slow-wake`. El código de Linux compila a objetos pero no se ha enlazado ni ejecutado, y en un Mac con Intel falla la pausa de giro.
  Las celdas de mosaico con muchas operaciones ejecutan 1,4 veces las instrucciones de Rust. `materialize` usa el del modo exacto hasta que llegue `stream-image`.
  Fallo de Rust: `State.fill_alpha = NaN` pasa `validate` y aborta en `canvas.rs:190`; un PDF no puede darlo.
- `pdffonts`: probar varios hilos con la misma fuente, y las pruebas que dibujan (tipo 3, texto perdido), con el renderizador.
- `flate`: los lectores sueltos (`Decoder.new`, `inflate`) crean sus tablas en cada llamada. Quien abra muchos flujos pequeños usa `fl.serial`.
