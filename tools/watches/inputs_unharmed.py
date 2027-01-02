"""pytest plugin: says which GenSurf tool changes the tolerances of its inputs"""
import collections, os
found=collections.defaultdict(lambda:[0,0,""])
def pytest_runtest_setup(item): found["_test"][2]=item.nodeid
def pytest_configure(config):
    import sys; sys.path.insert(0,os.environ["GS_REPO"])
    from freecad.GenSurf.features import base
    real=base.GSFeature.execute
    def execute(self,obj):
        seen=[]
        for o in obj.OutList:
            s=getattr(o,"Shape",None)
            if s is not None and hasattr(s,"Vertexes") and not s.isNull() and len(s.Faces)<200:
                seen+=[(o.Name,x,x.Tolerance) for x in s.Vertexes+s.Edges+s.Faces]
        try: return real(self,obj)
        finally:
            for name,x,t in seen:
                if x.Tolerance>1.01*t+1e-9:
                    f=found[type(self).__name__,x.ShapeType]; f[0]+=1
                    if x.Tolerance>f[1]: f[1]=x.Tolerance; f[2]=found["_test"][2]+f" {t:.1e}->{x.Tolerance:.1e}"
    base.GSFeature.execute=execute
def pytest_terminal_summary(terminalreporter):
    for k,v in found.items():
        if k!="_test": terminalreporter.write_line(f"HARM {k} {v}")
