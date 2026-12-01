"""성명 오탐 측정: 사람 이름이 거의 없는 글(법령 등 .md·.txt 폴더)에서 성명 후보를 모두 뽑는다 (D-72).
    python tools/name_eval/text_folder_check.py 폴더 결과.json   — 나온 후보는 대부분 오탐. 실제 개인정보 파일에는 쓰지 마세요.
"""
import sys, glob, collections, json, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from pii.detectors import Detector, normalize
d=Detector(enabled=["name"])
root=sys.argv[1]; out=sys.argv[2]
c=collections.Counter(); ex={}; rule=collections.Counter(); lines=0; recs=[]
for f in glob.glob(root+"/**/*.md",recursive=True)+glob.glob(root+"/**/*.txt",recursive=True):
    prev=[]
    for line in open(f,encoding="utf-8"):
        line=line.strip()
        if not line: continue
        lines+=1
        t=normalize(line)
        for x in d.scan(line, near=prev[-2:]):
            if x.type_id!="name": continue
            w=t[x.start:x.end]; c[w]+=1; rule[x.evidence[0].split("'")[0]]+=1
            if w not in ex: ex[w]=t[max(0,x.start-25):x.end+15]
            recs.append({"w":w,"s":x.start,"e":x.end,"line":t,"ev":x.evidence[0],"grade":x.grade})
        prev.append(line)
json.dump(recs,open(out,"w",encoding="utf-8"),ensure_ascii=False)
print("줄",lines,"성명 후보",sum(c.values()),"서로 다른 낱말",len(c))
print("규칙별",dict(rule))
for w,n in c.most_common(45): print(n,w,"|",ex[w])
