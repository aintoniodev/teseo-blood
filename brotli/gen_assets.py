#!/usr/bin/env python3
"""Genera los literales `b"..."` de los ficheros binarios de `src/brotli` (lo que en Rust hace `include_bytes!`).

uso: python3 -I gen_assets.py CARPETA_src/brotli CARPETA_DE_SALIDA
Escribe `dictionary.blood`, `context.blood` y `fixtures_tests.blood`, y vuelve a leer cada literal para comprobar sus bytes.
"""
import os, re, sys

src, out = sys.argv[1:3]

def lit(bs):
    s = []
    for c in bs:
        if c == 0x22: s.append('\\"')
        elif c == 0x5c: s.append('\\\\')
        elif 32 <= c < 127 and c != 0x24: s.append(chr(c))  # `$` interpola en los textos
        else: s.append('\\x%02x' % c)
    return 'b"' + ''.join(s) + '"'

def unlit(text):
    out, i = bytearray(), 0
    while i < len(text):
        if text[i] != '\\': out.append(ord(text[i])); i += 1
        elif text[i + 1] == 'x': out.append(int(text[i + 2:i + 4], 16)); i += 4
        else: out.append(ord(text[i + 1])); i += 2
    return bytes(out)

def emit(path, header, consts):
    text = header + '\nnamespace brotli\n\n'
    for doc, name, file in consts:
        data = open(os.path.join(src, file), 'rb').read()
        text += f'/// {doc}\npriv const {name}: [u8; {len(data)}] = {lit(data)}\n\n'
    open(os.path.join(out, path), 'w').write(text.rstrip('\n') + '\n')
    found = re.findall(r'^priv const (\w+): \[u8; (\d+)\] = b"(.*)"$', open(os.path.join(out, path)).read(), re.M)
    assert [f[0] for f in found] == [c[1] for c in consts]
    for (name, n, body), (_, _, file) in zip(found, consts):
        data = open(os.path.join(src, file), 'rb').read()
        assert unlit(body) == data and int(n) == len(data), name
        print(f'{path}: {name} = {file}, {n} bytes comprobados')

emit('dictionary.blood', '// Generado por gen_assets.py desde dictionary.bin; no editar.', [
    ('El diccionario estático del apéndice A (CRC-32 `0x5136cb04`), tomado de `libbrotlicommon` 1.2.1 (licencia MIT,\n/// The Brotli Authors).', 'DICTIONARY', 'dictionary.bin')])
emit('context.blood', '// Generado por gen_assets.py desde context.bin; no editar.', [
    ('Las tablas de contexto de 7.1: `Lut0`, `Lut1`, y `Lut2` desplazada y sin desplazar (datos de `libbrotlicommon`\n/// 1.2.1, licencia MIT).', 'CONTEXT', 'context.bin')])
emit('fixtures_tests.blood', '// Generado por gen_assets.py desde fixtures/*.br; no editar.', [
    (f'`fixtures/{n}.br`', f'FIXTURE_{n.upper()}', f'fixtures/{n}.br') for n in ['raw', 'blocks', 'large', 'metadata']])
