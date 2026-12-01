"""ONNX(onnxruntime) 로 바꾼 한국어 NER 측정 (D-74). 모델 파일(ner.onnx·ner.int8.onnx·tokenizer.json·labels.json)은
저장소에 넣지 않음 — 모델 라이선스 확인 전. 사용: python ort_eval.py 자료폴더 ner.int8.onnx
"""
import sys,json,re,time,random,glob,os,collections
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
from ort_ner import NER
n=NER(sys.argv[2]); SP=sys.argv[1]
def is_person(text,s,e): return any(t=="PS" and a<e and s<b for t,a,b,_ in n.spans([text])[0])
src=open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "final.py"),encoding="utf-8").read()+open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "heldout.py"),encoding="utf-8").read()
names=[]
for m in re.finditer(r'(?:NAMES|N)\s*=\s*"""(.*?)"""',src,re.S): names+=m.group(1).split()
names+=["이하은","김대중","박은중","이순","김나은","설은영","강서윤","정다은","남궁민수","김빛나","홍길동","김철수","우하늘","가은별","한결","김새봄","박솔잎"]
tpls=["성명: {}","{} 팀장이 설명했다.","담당 {} 주무관","{}님께 드립니다","작성자: {}","신청인 {}의 주소","이름 {} 연락처 010-1234-5678","{}"]
lost=[t.format(x) for x in names for t in tpls if not is_person(t.format(x),t.format(x).index(x),t.format(x).index(x)+len(x))]
tot=len(names)*len(tpls); print(f"[1] 합성 이름 문장 {tot}개 중 못 봄 {len(lost)} ({len(lost)/tot:.1%})")
fp=["주민번호","이나","심사","오행의","길이","조회","기반","이면","조회수","반부패","이며","추진내용","동기화","승인","반려","정보에","추천","한다","위임인","진행중","위하여","인하여","지명한","송달한","당시의","사람이","하여금","기상청","권한을","주주나","정원은"]
bad=[t.format(w) for w in fp for t in ("성명: {}","이름 {} 확인","{} 팀장이 말했다","담당 {} 주무관","{}") if is_person(t.format(w),t.format(w).index(w),t.format(w).index(w)+len(w))]
print(f"[2] 오탐 낱말 문장 {len(fp)*5}개 중 인명으로 봄 {len(bad)}")
recs=json.load(open(SP+"/hold_recs_old.json",encoding="utf-8"))
print(f"[3] 0.5.12 규칙 법령 오탐 {len(recs)} → 확인 뒤 {sum(is_person(r['line'],r['s'],r['e']) for r in recs)}")
lines=[l.strip() for f in glob.glob(SP+"/corpus/hold/kr/**/*.md",recursive=True) for l in open(f,encoding="utf-8") if l.strip()]
sample=random.Random(3).sample(lines,5000); t0=time.time(); hits=0
for i in range(0,5000,32):
    for r in n.spans([s[:400] for s in sample[i:i+32]]): hits+=sum(1 for x in r if x[0]=="PS")
print(f"[4] 단독: 법령 5,000줄 인명 {hits}건, 줄당 {(time.time()-t0)/5000*1000:.1f}ms")
