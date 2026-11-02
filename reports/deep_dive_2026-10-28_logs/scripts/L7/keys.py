import json,sys
def walk(o, p="", d=0, maxd=4):
    if d>maxd: return
    if isinstance(o, dict):
        for k,v in o.items():
            t = type(v).__name__
            ln = len(v) if hasattr(v,'__len__') and not isinstance(v,str) else ''
            print("  "*d + f"{k}: {t} {ln}" + (f" = {v!r}"[:120] if not isinstance(v,(dict,list)) else ""))
            walk(v, p+"/"+k, d+1, maxd)
    elif isinstance(o, list) and o:
        if isinstance(o[0], (dict,list)):
            print("  "*d + f"[0] of {len(o)}")
            walk(o[0], p+"[0]", d+1, maxd)
f = sys.argv[1]; md = int(sys.argv[2]) if len(sys.argv)>2 else 3
walk(json.load(open(f, encoding='utf-8')), maxd=md)
