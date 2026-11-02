import sys, pickle
sys.path.insert(0, r"C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L1")
rs = pickle.load(open(r"C:/Users/kudou/AppData/Local/Temp/claude/C--Users-kudou---AI/21213efe-785d-4fdf-9114-1441d1c66aec/scratchpad/wf/L1/races.pkl","rb"))
print(len(rs)); r=rs[0]
for k,v in r.items(): print(k, type(v).__name__, (v if not hasattr(v,'__len__') or len(v)<20 else str(v)[:120]))
print(min(x["date"] for x in rs), max(x["date"] for x in rs))
