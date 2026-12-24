import subprocess,sys,os,glob,tempfile,concurrent.futures as cf,collections
N,V=sys.argv[1:3]; O="/tmp/teseo-blood/arena/pdf-arena/out"
fs=[(d,f) for d in ("reales","conforme") for f in sorted(glob.glob(f"{O}/{d}/**/*.pdf",recursive=True))]+[("monstruos",f) for f in sorted(glob.glob(f"{O}/singularidad_*.pdf")) if "gigapixel" not in f]
def lado(x,f,t):
    try: r=subprocess.run([x,f,"600",t,"1"],capture_output=True,timeout=60,env={**os.environ,"TESEO_THREADS":"3"})
    except subprocess.TimeoutExpired: return "tarda"
    p=t+"_p1.ppm"
    if os.path.exists(p):
        d=open(p,"rb").read(); os.remove(p); return d
    return "error"
def uno(c):
    d,f=c
    with tempfile.TemporaryDirectory() as t: a,b=lado(N,f,t+"/a"),lado(V,f,t+"/b")
    if a==b: return d,"igual",f
    if isinstance(a,str) or isinstance(b,str): return d,"solo uno dibuja",f
    return d,"otros píxeles",f
c=collections.Counter(); m=[]
with cf.ThreadPoolExecutor(3) as ex:
    for d,k,f in ex.map(uno,fs): c[d,k]+=1; (k!="igual" and d=="monstruos") and m.append(os.path.basename(f)+": "+k)
for k,v in sorted(c.items()): print(*k,v)
print(m)
