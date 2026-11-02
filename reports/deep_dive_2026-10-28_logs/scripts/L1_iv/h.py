import hashlib
R=r"C:\Users\kudou\競馬AI"
for f in ["src/keiba_ai/model_v2.py","uv.lock","src/keiba_ai/features.py","src/keiba_ai/model.py","src/keiba_ai/probabilities.py"]:
    b=open(R+"/"+f,"rb").read()
    print(f, hashlib.sha256(b).hexdigest()[:8], hashlib.sha256(b.replace(b"\r\n",b"\n")).hexdigest()[:8], b.count(b"\r\n"))
