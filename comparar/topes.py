#!/usr/bin/env python3
"""Cortes y coste de los trazos, contra otra versión.

    topes.py REFERENCIA NUEVO [--lados 1000,400] [--hilos 1,3] [--solo texto] [--pdf CARPETA]... [--guarda F.json]

Hace los PDF de FAMILIAS (sintéticos, con semilla fija), les suma los de las carpetas que se le den y dibuja cada uno con los dos programas.
Es un fallo que NUEVO corte lo que a REFERENCIA le cuesta menos de 200 G instrucciones, o que gaste más de 300 G. Sale con 1 si hay alguno.
También que falte tinta: un 5 %, o medio nivel en los `tapa_`. Lo que REFERENCIA corta o no acaba no dice nada de lo que cuesta entero, y solo se le mira el gasto.
"""
import sys, os, re, math, random, zlib, json, tempfile, subprocess as sp
from concurrent.futures import ThreadPoolExecutor

LIBRE, TOPE, PLAZO = 200e9, 300e9, int(os.environ.get("PLAZO", 100))

def escribe(ruta, dibujo, lado=1000, recursos='', mas=()):
    datos = zlib.compress(dibujo.encode(), 9)
    objetos = [b'<</Type/Catalog/Pages 2 0 R>>', b'<</Type/Pages/Kids[3 0 R]/Count 1>>',
               b'<</Type/Page/Parent 2 0 R/MediaBox[0 0 %d %d]/Contents 4 0 R/Resources<</ExtGState<</a<</CA .4>>/m 6 0 R>>%s>>>>' % (lado, lado, recursos.encode()),
               b'<</Filter/FlateDecode/Length %d>>stream\n' % len(datos) + datos + b'\nendstream', *(m.encode() for m in mas)]
    fuera, sitios = bytearray(b'%PDF-1.7\n'), []
    for i, o in enumerate(objetos):
        sitios.append(len(fuera)); fuera += b'%d 0 obj\n' % (i + 1) + o + b'\nendobj\n'
    x = len(fuera)
    fuera += b'xref\n0 %d\n0000000000 65535 f \n' % (len(sitios) + 1) + b''.join(b'%010d 00000 n \n' % s for s in sitios)
    fuera += b'trailer\n<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n' % (len(sitios) + 1, x)
    with open(ruta, 'wb') as f: f.write(fuera)

def linea(p): return ' '.join('%.1f %.1f %s' % (x, y, 'l' if i else 'm') for i, (x, y) in enumerate(p))
def azar(r, n): return ' '.join('%.1f %.1f m %.1f %.1f l' % tuple(r.uniform(0, 1000) for _ in range(4)) for _ in range(n))
def cortas(r, n, largo=30):
    o = []
    for _ in range(n):
        x, y, a = r.uniform(0, 1000), r.uniform(0, 1000), r.uniform(0, 6.283)
        o.append('%.1f %.1f m %.1f %.1f l' % (x, y, x + largo * math.cos(a), y + largo * math.sin(a)))
    return ' '.join(o)
def quebrada(r, n): return linea([(r.uniform(0, 1000), r.uniform(0, 1000)) for _ in range(n + 1)])
def curvas(r, n): return '500 500 m ' + ' '.join('%.0f %.0f %.0f %.0f %.0f %.0f c' % tuple(r.uniform(0, 1000) for _ in range(6)) for _ in range(n))
def paseo(r, n, paso=4, giro=.5):
    x = y = 500.0; a = 0.0; p = [(x, y)]
    for _ in range(n):
        a += r.gauss(0, giro); x += paso * math.cos(a); y += paso * math.sin(a)
        if not 0 < x < 1000: a = math.pi - a; x = min(max(x, 0), 1000)
        if not 0 < y < 1000: a = -a; y = min(max(y, 0), 1000)
        p.append((x, y))
    return linea(p)
def serie(r, n): return linea([(1000 * i / n, 500 + 300 * math.sin(i / n * 9) + r.gauss(0, 60)) for i in range(n + 1)])
def niveles(r, n):
    o = []
    for k in range(max(n // 400, 1)):
        R = 5 + 470 * k / max(n // 400, 1); f = r.uniform(0, 6)
        o.append(linea([(500 + R * (1 + .06 * math.sin(9 * t + f)) * math.cos(t), 500 + R * (1 + .06 * math.sin(9 * t + f)) * math.sin(t)) for t in (6.2832 * q / 400 for q in range(400))]) + ' h')
    return ' '.join(o)
def abanico(r, n): return ' '.join('500 500 m %.1f %.1f l' % (500 + 480 * math.cos(6.2832 * i / n), 500 + 480 * math.sin(6.2832 * i / n)) for i in range(n))
def ovillo(r, n): return linea([(500 + 480 * math.cos(2 * math.pi * i * .3819), 500 + 480 * math.sin(2 * math.pi * i * .3819)) for i in range(n)])
def rejilla(r, n): return ' '.join('%.2f 0 m %.2f 1000 l 0 %.2f m 1000 %.2f l' % (4 * (1000 * i / n,)) for i in range(n))

# Los tamaños de cada familia y sus estilos; los más caros, sin los anchos ni los guiones.
CLASES = {'azar': (azar, (1500, 4000, 9000)), 'cortas': (cortas, (6000, 30000, 100000)), 'quebrada': (quebrada, (1500, 5000)), 'curvas': (curvas, (300, 1000)),
          'paseo': (paseo, (10000, 60000)), 'serie': (serie, (10000, 50000)), 'niveles': (niveles, (20000, 100000)), 'abanico': (abanico, (1000, 5000)),
          'ovillo': (ovillo, (1000, 5000)), 'rejilla': (rejilla, (400, 2000))}
ESTILOS = {'fino': '.3 w', 'uno': '1 w', 'gordo': '6 w 1 j 1 J', 'guion': '1 w [6 3] 0 d', 'guiongordo': '5 w 1 J [9 7] 0 d'}

def flujo(claves, datos): return '<<%s/Length %d>>stream\n%s\nendstream' % (claves, len(datos), datos)

def revision(carpeta):
    """Los que se cortaban sin deber en la revisión de `union131`, o los que gastaban más que enteros."""
    r = random.Random(131); pon = lambda nombre, *x, **y: escribe('%s/%s.pdf' % (carpeta, nombre), *x, **y)
    pon('rev_quebrada_9000', '1 w ' + quebrada(r, 9000) + ' S')
    pon('rev_serie_100000', '.5 w ' + serie(r, 100000) + ' S')
    pon('rev_ovillo_12000', '.5 w ' + linea([(500 + 480 * math.cos(97 * i), 500 + 480 * math.sin(97 * i)) for i in range(12000)]) + ' h S')
    ida = '300 950 700 950 900 500 c 700 950 300 950 100 500 c '
    pon('rev_ida_guion', '20 w [30 9] 0 d 100 500 m ' + ida * 1500 + 'S')
    enredo = '.7 .4 -.2 1.1 5 -9 cm 50 30 m ' + ' '.join('%.4f %.4f %.4f %.4f %.4f %.4f c' % tuple(r.uniform(0, 95) for _ in range(6)) for _ in range(320))
    pon('rev_guion_curvas', '2 j 2 J 20 w 1 M [7 3] 2 d ' + enredo + ' S', 100)
    pon('rev_mascara', '/m gs .1 .2 .7 rg 0 0 1000 1000 re f', mas=[
        flujo('/Type/XObject/Subtype/Form/BBox[0 0 1000 1000]/Group<</S/Transparency/CS/DeviceGray>>', '1 G .3 w ' + azar(r, 12000) + ' S'), '<</SMask<</S/Luminosity/G 5 0 R>>>>'])
    pon('rev_tenues', '1000 w [.001 .001] 0 d 0 0 1 RG ' + '0 250 m 500 250 l S ' * 2000, 500)
    # Lo que se comía el fondo: aquí la tinta tiene que ser la misma.
    pon('tapa_funcion', '0 .6 0 rg 0 0 100 100 re f /S sh', 100, '/Shading<</S 5 0 R>>', ['<</ShadingType 1/ColorSpace/DeviceRGB/Domain[0 100 0 100]/Function 7 0 R>>', 'null',
        flujo('/FunctionType 4/Domain[0 100 0 100]/Range[0 1 0 1 0 1]', '{pop 50 lt {1 0 0}{0 1 sub sqrt 0 0} ifelse}')])
    for nombre, giro in (('giro', '.7071 .7071 -.7071 .7071 0 0'), ('parte', '1 0 0 1 .37 .61')):
        pon('tapa_mosaico_' + nombre, '0 0 .4 rg 0 0 100 100 re f /Pattern cs /P scn 0 0 100 100 re f', 100, '/Pattern<</P 5 0 R>>', [
            flujo('/PatternType 1/PaintType 1/TilingType 1/BBox[0 0 10 10]/XStep 10/YStep 10/Matrix[%s]/Resources<<>>' % giro, '.1 .1 .1 rg 0 0 10 10 re f')])

def familias(carpeta):
    revision(carpeta)
    for clase, (hace, tallas) in CLASES.items():
        for n in tallas:
            dibujo = hace(random.Random(clase + str(n)), n)
            for estilo, orden in ESTILOS.items(): escribe('%s/%s_%d_%s.pdf' % (carpeta, clase, n, estilo), orden + ' ' + dibujo + ' S')
    r = random.Random(7)
    escribe(carpeta + '/sueltas_20000.pdf', '.7 w ' + ' '.join('%.1f %.1f m %.1f %.1f l S' % tuple(r.uniform(0, 1000) for _ in range(4)) for _ in range(20000)))
    escribe(carpeta + '/sueltas_alfa.pdf', '3 w /a gs ' + ' '.join('%.1f %.1f m %.1f %.1f l S' % tuple(r.uniform(0, 1000) for _ in range(4)) for _ in range(6000)))
    escribe(carpeta + '/enorme_quebrada.pdf', '1 w ' + quebrada(r, 60000) + ' S')
    escribe(carpeta + '/enorme_curvas.pdf', '2 w [4 3] 0 d ' + curvas(r, 8000) + ' S')

def mide(programa, pdf, lado, hilos):
    with tempfile.TemporaryDirectory() as d:
        try: p = sp.run(['/usr/bin/time', '-l', programa, pdf, str(lado), d + '/x', '1'], capture_output=True, text=True, errors='replace', timeout=PLAZO, env={**os.environ, 'TESEO_THREADS': str(hilos)})
        except sp.TimeoutExpired: return None
        g, m = re.search(r'(\d+)\s+instructions', p.stderr), re.search(r'(\d+)\s+peak', p.stderr)
        tinta = None
        if os.path.exists(d + '/x_p1.ppm'):
            b = open(d + '/x_p1.ppm', 'rb').read()[-lado * lado * 3:]
            tinta = 255 - sum(b[::3]) / max(len(b[::3]), 1)
        return dict(g=int(g[1]) if g else 0, mb=int(m[1]) / 1e6 if m else 0, corte='demasiado' in p.stderr, mal=p.returncode != 0, tinta=tinta)

def main():
    a = sys.argv[1:]; opcion = {'--lados': '1000', '--hilos': '3', '--solo': '', '--guarda': ''}; carpetas, libres = [], []
    while a:
        x = a.pop(0)
        if x == '--pdf': carpetas.append(a.pop(0))
        elif x in opcion: opcion[x] = a.pop(0)
        else: libres.append(x)
    referencia, nuevo = libres
    with tempfile.TemporaryDirectory() as d:
        familias(d)
        pdfs = [os.path.join(c, f) for c in [d] + carpetas for f in sorted(os.listdir(c)) if f.endswith('.pdf') and opcion['--solo'] in f]
        tareas = [(f, int(l), int(h)) for f in pdfs for l in opcion['--lados'].split(',') for h in opcion['--hilos'].split(',')]
        with ThreadPoolExecutor(3) as e:
            pares = [(e.submit(mide, referencia, *t) if referencia != '-' else None, e.submit(mide, nuevo, *t)) for t in tareas]
            viejos, nuevos = zip(*pares)
            malos, todo = 0, []
            for t, v, n in zip(tareas, viejos, nuevos):
                v, n = v and v.result(), n.result()
                entera = v and not v['corte'] and not v['mal']
                falta = entera and n and v['tinta'] and n['tinta'] is not None and n['tinta'] < v['tinta'] * .95
                falta = falta or os.path.basename(t[0]).startswith('tapa_') and entera and n and abs(n['tinta'] - v['tinta']) > .5
                mal = n is None or n['mal'] or n['g'] > TOPE or bool(entera and v['g'] < LIBRE and (n['corte'] or falta))
                malos += mal
                todo.append((os.path.basename(t[0]), t[1], t[2], v, n))
                dice = lambda r: ' >plazo' if r is None else '%7.2f G %4.0f MB%s%s' % (r['g'] / 1e9, r['mb'], ' CORTE' if r['corte'] else '', ' ERROR' if r['mal'] else '')
                print('%-28s %5d px %d h | %s | %s%s%s' % (*todo[-1][:3], dice(v) if referencia != '-' else '', dice(n), ' FALTA TINTA' if falta else '', '  <-- MAL' if mal else ''), flush=True)
        if opcion['--guarda']: json.dump(todo, open(opcion['--guarda'], 'w'))
        print('%d dibujos, %d mal' % (len(todo), malos))
        return malos != 0

if __name__ == '__main__': sys.exit(main())
