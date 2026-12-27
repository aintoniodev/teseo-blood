"""Compara `comparar kernels` (Blood) con `referencia kernels` (Rust) sobre entradas generadas.

uso: python3 -I comparar/kernels.py BLOOD RUST [--seed 1] [--scale 1.0]

Cada caso es «clase semilla cuenta» y los dos generan las mismas entradas. La clase `gpu` compara además, dentro de cada
lado, la suma de la GPU con la de las rondas de la CPU, y se repite con TESEO_GPU=0.
"""
import argparse, os, platform, subprocess, sys, tempfile, time

p = argparse.ArgumentParser()
p.add_argument("blood"); p.add_argument("rust")
p.add_argument("--seed", type=int, default=1)
p.add_argument("--scale", type=float, default=1.0)
a = p.parse_args()
t0 = time.time()

# clase -> (casos, cuenta por caso, valores que compara cada unidad de cuenta)
PLAN = {
    "trig-len": (1, 1),
    "trig": (20, 100_000),
    "f4": (10, 30_000),
    "edge": (10, 30_000),
    "grid": (10, 100_000),
    "fold": (5, 100_000),
    "modular": (20, 300),
    "mask": (20, 300),
    "general": (20, 300),
    "libm": (10, 25_000),
}
# Fuera de NEON, Rust usa rondas escalares que solo coinciden dentro del contrato (con otro módulo dividen por cero):
# los primeros casos de cada cuenta nunca se salen de él.
if platform.machine() not in ("arm64", "aarch64"):
    PLAN.update({"modular": (4000, 1), "mask": (2000, 3), "general": (4000, 1)})
# Rondas de cada caso de GPU: pocas, salvo dos que pasan de un despacho (5000).
GPU_ROUNDS = [1, 2, 7, 8, 9, 101, 5001, 10_003]


def cases(kind_counts):
    out = []
    for kind, (many, count) in kind_counts.items():
        for k in range(many):
            out.append(f"{kind} {a.seed * 1000 + k} {max(1, int(count * a.scale))}")
    return out


def run(binary, lines, gpu_off=False):
    with tempfile.NamedTemporaryFile("w", suffix=".casos", delete=False) as f:
        f.write("\n".join(lines) + "\n")
        path = f.name
    env = dict(os.environ)
    env.pop("TESEO_GPU", None)
    if gpu_off:
        env["TESEO_GPU"] = "0"
    r = subprocess.run([binary, "kernels", path], capture_output=True, env=env, timeout=600)
    os.unlink(path)
    blocks = {}
    current = None
    for line in r.stdout.split(b"\n"):
        if line.startswith(b"caso "):
            current = line[5:].decode()
            blocks[current] = []
        elif current is not None and line:
            blocks[current].append(line)
    return r.returncode, r.stderr, blocks


total = differences = values = traps = 0
gpu_checked = gpu_absent = 0


def compare(lines, gpu_off=False):
    global total, differences, values, traps, gpu_checked, gpu_absent
    rc_b, err_b, blood = run(a.blood, lines, gpu_off)
    rc_r, err_r, rust = run(a.rust, lines, gpu_off)
    if rc_r != 0:
        sys.exit(f"la referencia falló ({rc_r}): {err_r[-2000:]!r}")
    if rc_b != 0:
        traps += 1
        print(f"Blood salió con {rc_b} en «{list(blood)[-1] if blood else '?'}»: {err_b[-800:]!r}")
    for case in lines:
        total += 1
        got, want = blood.get(case), rust.get(case)
        if got != want or want is None:
            differences += 1
            if differences <= 8:
                where = next((i for i, (x, y) in enumerate(zip(got or [], want or [])) if x != y), 0)
                print(f"DIFIERE «{case}» línea {where}: blood {(got or [b''])[where][:160]!r} rust {(want or [b''])[where][:160]!r}")
            continue
        kind = case.split()[0]
        if kind == "trig-len":
            values += sum(len(l.split()) for l in want)
        elif kind == "gpu":
            for line in want:
                words = line.split()
                cpu, tail = words[1], words[3:]
                if tail == [b"sin", b"GPU"]:
                    gpu_absent += 1
                elif tail != [cpu]:
                    differences += 1
                    print(f"DIFIERE GPU y CPU en «{case}»: {line!r}")
                else:
                    gpu_checked += 1
                values += int(cpu.split(b":")[0])
        else:
            values += sum(int(w.split(b":")[0]) for l in want for w in l.split() if b":" in w)


compare(cases(PLAN))
gpu_lines = [f"gpu {a.seed * 100 + i} {n}" for i, n in enumerate(GPU_ROUNDS)]
compare(gpu_lines)
ran_gpu = gpu_checked
compare(gpu_lines[:5], gpu_off=True)
if gpu_checked != ran_gpu:
    differences += 1
    print("TESEO_GPU=0 no apagó la GPU")

print(f"casos {total}, valores {values}, envíos a la GPU comprobados {gpu_checked}, sin GPU {gpu_absent}, "
      f"diferencias {differences}, abortos {traps}, {time.time() - t0:.1f} s")
sys.exit(1 if differences or traps else 0)
