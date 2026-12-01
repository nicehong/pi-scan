"""한국어 NER 모델 측정 (D-73) — 배포본에는 넣지 않은 시험 도구. 별도 환경에 torch(CPU)·transformers 를 설치하고
    python tools/name_eval/ner_eval.py 자료폴더   (자료폴더: hold_recs_old.json·hold_recs.json·corpus/hold — text_folder_check.py 로 만듦)
"""
import os,sys,json,re,time,random,glob
os.environ["HF_HOME"]=os.path.dirname(os.path.abspath(__file__))+"/cache"
from transformers import AutoTokenizer, AutoModelForTokenClassification, pipeline
M="Leo97/KoELECTRA-small-v3-modu-ner"
p=pipeline("token-classification",model=AutoModelForTokenClassification.from_pretrained(M),tokenizer=AutoTokenizer.from_pretrained(M),aggregation_strategy="simple",device=-1)
def persons(text):
    return [(x["start"],x["end"]) for x in p(text) if x["entity_group"]=="PS"]
def is_person(text,s,e):
    return any(a<e and s<b for a,b in persons(text))      # 후보 자리와 겹치는 인명이 있으면 이름
SP=sys.argv[1]
# 1) 합성 이름
src=open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "final.py"),encoding="utf-8").read()+open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "heldout.py"),encoding="utf-8").read()
names=[]
for m in re.finditer(r'(?:NAMES|N)\s*=\s*"""(.*?)"""',src,re.S): names+=m.group(1).split()
names+=["이하은","김대중","박은중","이순","김나은","설은영","강서윤","정다은","남궁민수","김빛나","홍길동","김철수","우하늘","가은별","한결","김새봄","박솔잎"]
tpls=["성명: {}","{} 팀장이 설명했다.","담당 {} 주무관","{}님께 드립니다","작성자: {}","신청인 {}의 주소","이름 {} 연락처 010-1234-5678","{}"]
t0=time.time(); lost=[]
for n in names:
    for t in tpls:
        line=t.format(n); s=line.index(n)
        if not is_person(line,s,s+len(n)): lost.append(line)
tot=len(names)*len(tpls)
print(f"[1] 합성 이름 문장 {tot}개 중 NER 가 인명으로 못 본 것 {len(lost)} ({len(lost)/tot:.1%}), 문장당 {(time.time()-t0)/tot*1000:.0f}ms")
import collections; print("   틀별:",collections.Counter(next(t for t in tpls if t.format(l.split()[0] if False else '').strip() and False) if False else ("단독" if l in names else l.split()[0]) for l in lost).most_common(8)); print("   예:",lost[:12])
# 2) 제보 오탐 낱말
fp=["주민번호","이나","심사","오행의","길이","조회","기반","이면","조회수","반부패","이며","추진내용","동기화","승인","반려","정보에","추천","한다","위임인","진행중","위하여","인하여","지명한","송달한","당시의","사람이","하여금","기상청","권한을","주주나","정원은"]
bad=[]
for w in fp:
    for t in ("성명: {}","이름 {} 확인","{} 팀장이 말했다","담당 {} 주무관","{}"):
        line=t.format(w); s=line.index(w)
        if is_person(line,s,s+len(w)): bad.append(line)
print(f"[2] 제보·법령 오탐 낱말 문장 {len(fp)*5}개 중 NER 가 인명으로 본 것 {len(bad)}",bad)
# 3) 0.5.12 규칙 후보(미공개 법령) → NER 로 거르기
recs=json.load(open(SP+"/hold_recs_old.json",encoding="utf-8"))
kept=[r["w"] for r in recs if is_person(r["line"],r["s"],r["e"])]
print(f"[3] 0.5.12 규칙의 미공개 법령 오탐 {len(recs)}건 → NER 확인 뒤 {len(kept)}건",kept)
recs2=json.load(open(SP+"/hold_recs.json",encoding="utf-8"))
print(f"    D-72 규칙 후보 {len(recs2)}건 → NER 확인 뒤 {sum(is_person(r['line'],r['s'],r['e']) for r in recs2)}건")
# 4) NER 단독 — 미공개 법령에서 무작위 5,000줄
lines=[l.strip() for f in glob.glob(SP+"/corpus/hold/kr/**/*.md",recursive=True) for l in open(f,encoding="utf-8") if l.strip()]
R=random.Random(3); sample=R.sample(lines,5000)
t0=time.time(); hits=[]
for i in range(0,len(sample),32):
    batch=sample[i:i+32]
    for line,out in zip(batch,p(batch,batch_size=32)):
        for x in out:
            if x["entity_group"]=="PS": hits.append((x["word"],round(float(x["score"]),2),line[:60]))
el=time.time()-t0
print(f"[4] NER 단독: 법령 5,000줄에서 인명 {len(hits)}건, 줄당 {el/5000*1000:.1f}ms (32줄 묶음)")
for h in hits[:25]: print("   ",h)
