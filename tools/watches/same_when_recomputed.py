"""pytest plugin: after each test, recompute everything once more: shapes, names and issues must stay"""
import os, pytest, collections, time
found=[]; n=[0,0]
def state(o):
    s=o.Shape
    if s.isNull(): return None
    return (len(s.Faces),len(s.Edges),round(s.Area if s.Faces else s.Length,5)), dict(s.ElementMap) if s.ElementMapSize and len(s.Faces)<100 else {}, sorted(i.key for i in o.Proxy.issues())
@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    out=yield
    if out.excinfo: return
    doc=item.funcargs.get("doc") if hasattr(item,"funcargs") else None
    try:
        if doc is None: return
        g=[o for o in doc.Objects if hasattr(o,"GenSurfAlgo") and hasattr(o,"Shape")]
        if not g or len(g)>25: return
        for o in g: o.touch()
        t=time.time(); doc.recompute()
        if time.time()-t>15: return
        a=[(o.Name,o.Label,type(o.Proxy).__name__,state(o),o.isValid()) for o in g]
        for o in g: o.touch()
        doc.recompute(); n[0]+=1
        for (name,label,kind,was,ok),o in zip(a,g):
            n[1]+=1; now=state(o); what=[]
            if ok!=o.isValid(): what.append(f"valid {ok}->{o.isValid()} {o.getStatusString()[:80]}")
            if (was is None)!=(now is None): what.append("null")
            elif was:
                if was[0]!=now[0] and (was[0][:2]!=now[0][:2] or abs(was[0][2]-now[0][2])>1e-6*max(was[0][2],1)): what.append(f"shape {was[0]}->{now[0]}")
                if was[1]!=now[1]: what.append(f"names {len(set(was[1])-set(now[1]))} of {len(was[1])} new, e.g. {next(iter(set(was[1])-set(now[1])),'(moved)')[:70]}")
                if was[2]!=now[2]: what.append(f"issues {was[2]}->{now[2]}")
            if what: found.append(f"{item.nodeid.split('/')[-1][:80]} {kind}: {'; '.join(what)}")
    except Exception as e: found.append(f"{item.nodeid.split('/')[-1][:80]} ERROR {type(e).__name__} {str(e)[:80]}")
def pytest_terminal_summary(terminalreporter):
    terminalreporter.write_line(f"TWICE looked at {n}"); [terminalreporter.write_line("TWICE "+x) for x in found]
