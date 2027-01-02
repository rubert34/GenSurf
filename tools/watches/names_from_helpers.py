"""pytest plugin: which tools give names that tell of an object that is not in the document"""
import collections, os, re
found=collections.defaultdict(lambda:[0,"",""]); now=[""]; ran=collections.Counter()
TAG=re.compile(r";:H-?([0-9a-f]+)")
def pytest_runtest_setup(item): now[0]=item.nodeid
def pytest_configure(config):
    import sys; sys.path.insert(0,os.environ["GS_REPO"])
    from freecad.GenSurf.features import base, steady_names as SN
    real=base.GSFeature.execute
    def execute(self,obj):
        r=real(self,obj)
        try:
            s=obj.Shape
            if not s.isNull() and s.ElementMapSize and len(s.Faces)<200:
                ids={o.ID for o in obj.Document.Objects}; ran[type(self).__name__]+=1
                full=SN._in_full(s,s.ElementMap)
                bad=[t for t in full.values() if any(int(x,16) not in ids and int(x,16) for x in TAG.findall(t))]
                if bad:
                    f=found[type(self).__name__]; f[0]+=1
                    if not f[1]: f[1]=now[0]; f[2]=f"{len(bad)}/{len(full)} {bad[0][:110]}"
        except Exception as e: found["error "+type(e).__name__][0]+=1
        return r
    base.GSFeature.execute=execute
def pytest_terminal_summary(terminalreporter):
    for k,v in found.items(): terminalreporter.write_line(f"TAG {k} of {ran[k]} {v}")
