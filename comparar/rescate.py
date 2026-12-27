# fuzz_rescate.py PROG_TRAMPA PROG: PROG_TRAMPA falla a propósito en `ri` (al leer), con un trazo de 77.25 (al dibujar) y al
# abrir un fichero con «T» en el byte 9. Cada página tiene que salir igual que en PROG sin la pieza que falla.
import subprocess,sys,os,hashlib,tempfile
T,P=map(os.path.abspath,sys.argv[1:3]); mal=0
FONDO=b"1 0 0 rg 10 10 80 80 re f 0 0 1 rg 60 60 90 90 re f "
FIN=b" 0 1 0 rg 120 20 60 60 re f 0 0 0 RG 3 w 5 5 m 190 190 l S "
def pdf(c,x=b"",cab=b"%PDF-1.7\n"):
    o=[b"<< /Type /Catalog /Pages 2 0 R >>",b"<< /Type /Pages /Kids [3 0 R 3 0 R] /Count 2 >>",
       b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R /Resources << /XObject << /X 5 0 R >> >> >>",
       b"<< /Length %d >>\nstream\n%s\nendstream"%(len(c),c),b"<< /Type /XObject /Subtype /Form /BBox [0 0 200 200] /Length %d >>\nstream\n%s\nendstream"%(len(x),x)]
    b=cab; at=[]
    for i,s in enumerate(o): at.append(len(b)); b+=b"%d 0 obj\n%s\nendobj\n"%(i+1,s)
    return b+b"xref\n0 6\n0000000000 65535 f \n"+b"".join(b"%010d 00000 n \n"%a for a in at)+b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"%len(b)
def dib(p,b,h):
    with tempfile.TemporaryDirectory() as t:
        open(t+"/a.pdf","wb").write(b)
        r=subprocess.run([p,t+"/a.pdf","300",t+"/s","1","2"],capture_output=True,timeout=60,env={**os.environ,"TESEO_THREADS":h})
        return r.returncode,[hashlib.md5(open(t+"/s_p%d.ppm"%n,"rb").read()).hexdigest()[:8] if os.path.exists(t+"/s_p%d.ppm"%n) else "nada" for n in(1,2)],r.stderr.decode()
G=b" 77.25 w 100 0 m 100 200 l S 3 w "; g=b" 77.25 w 100 0 m 100 200 l n 3 w "
CASOS={"leer":(pdf(FONDO+b"/X ri"+FIN),pdf(FONDO+FIN)),"dibujar":(pdf(FONDO+G+FIN),pdf(FONDO+g+FIN)),
 "tres":(pdf(FONDO+b"/X ri"+G+b"/Y ri"+FIN),pdf(FONDO+g+FIN)),"en un formulario":(pdf(FONDO+b"/X Do"+FIN,FONDO+b"/X ri"+G+FIN),pdf(FONDO+b"/X Do"+FIN,FONDO+g+FIN)),
 "largo":(pdf(FONDO*400+G+FIN),pdf(FONDO*400+g+FIN)),
 "demasiadas":(pdf(FONDO+b"/X ri "*8+b"/X ri"+FIN),pdf(FONDO)),
 "al abrir":(pdf(FONDO+FIN,cab=b"%PDF-1.7\nTT"[:9]+b"T\n"),pdf(FONDO+FIN))}
for n,(a,b) in CASOS.items():
    r=[dib(T,a,h) for h in("1","3","14")]; q=dib(P,b,"3")
    ok=all(x[0]==0 and x[1]==q[1] and"contenido un" in x[2] and(n=="al abrir" or"saltado" in x[2]) for x in r); mal+=not ok
    print("bien" if ok else "MAL",n,r[0][2].splitlines()[-1] if ok else (r,q))
# Sin nada pintado, error y ningún fichero.
for n,a in(("solo lo que falla",pdf(b"/X ri")),("nada antes del noveno",pdf(b"/X ri "*9+FIN)),("anotación",pdf(b"q Q /X ri"))):
    r=[dib(T,a,h) for h in("1","3","14")]; ok=all(x[0]==1 and x[1]==["nada"]*2 for x in r); mal+=not ok; print("bien" if ok else "MAL",n,r[0] if ok else r)
# Un documento con 4 MB de contenido y trece páginas que fallan: la memoria no crece con los traps.
import re
def megas(p,b,lado,pags):
    with tempfile.TemporaryDirectory() as t:
        open(t+"/a.pdf","wb").write(b); r=subprocess.run(["/usr/bin/time","-l",p,t+"/a.pdf",lado,t+"/s"]+pags,capture_output=True,text=True,timeout=300)
        return int(re.search(r"(\d+)\s+maximum resident",r.stderr)[1])>>20
g=pdf(FONDO*60000+b"/X ri "*8+FIN); una,veces=megas(P,g,"300",["1"]),megas(T,g,"300",["1"]+["2"]*3)
ok=veces<1024; mal+=not ok; print("bien" if ok else "MAL","4 MB de contenido: sana %d MB, con unos 70 traps en cuatro páginas %d MB"%(una,veces))
H=b" 78.25 w 100 0 m 100 200 l S 3 w "; h=b" 78.25 w 100 0 m 100 200 l n 3 w "
for l in "1000","4000":
    b=pdf(FONDO*30+H+FIN); v=megas(T,b,l,["1"]); ok=v<1024; mal+=not ok; print("bien" if ok else "MAL","trap al pintar a %s px: %d MB"%(l,v))
r=[dib(T,pdf(FONDO*30+H+FIN),x) for x in("1","3","14")]; q=dib(P,pdf(FONDO*30+h+FIN),"3"); ok=all(x[1]==q[1] for x in r); mal+=not ok; print("bien" if ok else "MAL","pintando",r[0] if ok else(r,q))
print("mal:",mal)
