"""PyTorch 없이 onnxruntime·tokenizers·numpy 로 한국어 NER (배포를 흉내 낸 측정용)."""
import json, os, numpy as np, onnxruntime as ort
from tokenizers import Tokenizer
D=os.path.dirname(os.path.abspath(__file__))
class NER:
    def __init__(self, model="ner.int8.onnx"):
        so=ort.SessionOptions(); so.intra_op_num_threads=1; so.inter_op_num_threads=1
        self.s=ort.InferenceSession(os.path.join(D,model), so, providers=["CPUExecutionProvider"])
        self.t=Tokenizer.from_file(os.path.join(D,"tokenizer.json"))
        self.lab={int(k):v for k,v in json.load(open(os.path.join(D,"labels.json"),encoding="utf-8")).items()}
        self.names=[i.name for i in self.s.get_inputs()]
    def spans(self, texts):
        encs=self.t.encode_batch(texts); L=max(len(e.ids) for e in encs)
        ids=np.zeros((len(encs),L),np.int64); am=np.zeros_like(ids); tt=np.zeros_like(ids)
        for i,e in enumerate(encs): ids[i,:len(e.ids)]=e.ids; am[i,:len(e.ids)]=1
        feed={"input_ids":ids,"attention_mask":am,"token_type_ids":tt}
        logits=self.s.run(None,{k:feed[k] for k in self.names})[0]
        out=[]
        for i,e in enumerate(encs):
            pr=np.exp(logits[i]-logits[i].max(-1,keepdims=True)); pr/=pr.sum(-1,keepdims=True)
            res=[]; cur=None
            for j,(tid,(a,b)) in enumerate(zip(e.ids,e.offsets)):
                if a==b: cur=None; continue                      # [CLS]·[SEP]
                lab=self.lab[int(pr[j].argmax())]
                if lab=="O": cur=None; continue
                bi,typ=lab.split("-") if "-" in lab else ("B",lab)
                if bi in ("B",) and len(typ)<=3 and lab.startswith(("B-","I-")): bi,typ=lab[0],lab[2:]
                if cur and cur[0]==typ and bi=="I" or (cur and cur[0]==typ and a==cur[2]):
                    cur[2]=b; cur[3].append(float(pr[j].max()))
                else:
                    cur=[typ,a,b,[float(pr[j].max())]]; res.append(cur)
            out.append([(t,a,b,sum(sc)/len(sc)) for t,a,b,sc in res])
        return out
