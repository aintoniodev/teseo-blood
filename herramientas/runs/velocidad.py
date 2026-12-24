"""velocidad.py [-n REPETICIONES] [-s SESIONES,…] NOMBRE=BINARIO…: las 17 sesiones de la arena, un programa detrás de otro y alternando.
Da el mejor tiempo real, CPU, instrucciones, ciclos y memoria máxima. Avisa si el dibujo no es igual al del primero."""
import sys,subprocess,tempfile,re,hashlib,os,argparse
O="/tmp/teseo-blood/arena/pdf-arena/out/singularidad_%s.pdf"
S=[(m,[1]) for m in "fractal abismo gigapixel infinito malla babel oraculo firmamento enigma guiones ovillo cebolla pergamino helipuerto".split()]
S=[(m,m,p) for m,p in S]+[("infinito:aleatoria","infinito",[654321]),("infinito:honda","infinito",[999999]),("babel:zoom","babel",[2])]
a=argparse.ArgumentParser(); a.add_argument("-n",type=int,default=3); a.add_argument("-s",default=""); a.add_argument("-l",default="1008"); a.add_argument("bins",nargs="+"); a=a.parse_args()
B=[b.split("=",1) for b in a.bins]; q=set(a.s.split(",")) if a.s else None
def una(b,f,ps):
    with tempfile.TemporaryDirectory() as t:
        try: r=subprocess.run(["/usr/bin/time" if sys.platform=="darwin" else "/tmp/teseo-blood/bin/mide","-l",b,f,a.l,t+"/x",*map(str,ps)],capture_output=True,text=True,timeout=90)
        except subprocess.TimeoutExpired: return None
        h=hashlib.sha256()
        for x in sorted(os.listdir(t)): h.update(open(f"{t}/{x}","rb").read())
        e=r.stderr; g=lambda p:float((re.search(r"([\d.,]+)\s+"+p,e) or [0,"0"])[1].replace(",","."))
        return dict(real=g("real"),cpu=g("user")+g("sys"),ins=g("instructions retired")/1e9,cic=g("cycles elapsed")/1e9,mb=g("maximum resident")/2**20,h=h.hexdigest()[:8] if r.returncode==0 and os.listdir(t) else "ERROR")
print(f"{'sesión':20}{'programa':10}{'real':>8}{'cpu':>8}{'G ins':>9}{'G cic':>9}{'MB':>7}")
for n,m,ps in S:
    if q and n not in q: continue
    f=O%m
    if not os.path.exists(f): print(n,"falta el PDF"); continue
    R={k:[] for k,_ in B}
    for _ in range(a.n):
        for k,b in B: R[k].append(una(b,f,ps))
    base=None
    for k,_ in B:
        v=[x for x in R[k] if x]
        if not v: print(f"{n:20}{k:10} > 90 s"); continue
        d={c:min(x[c] for x in v) for c in("real","cpu","ins","cic","mb")}; base=base or (d,v[0]["h"])
        print(f"{n:20}{k:10}{d['real']:8.2f}{d['cpu']:8.2f}{d['ins']:9.2f}{d['cic']:9.2f}{d['mb']:7.0f}  {'' if v[0]['h']==base[1] else 'DISTINTO '}{v[0]['h'] if v[0]['h']=='ERROR' else ''} ×{d['cic']/max(base[0]['cic'],1e-9):.2f}",flush=True)
