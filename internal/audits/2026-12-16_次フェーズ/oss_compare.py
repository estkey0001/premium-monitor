import sys, time, difflib
sys.path.insert(0, ".")  # リポジトリのルートで実行する
import warnings; warnings.filterwarnings("ignore")
from price_parser import Price
from stdnum import ean
from rapidfuzz import fuzz
from src.market.price_text import parse_price_guarded
from src.discovery.engine.extract.evidence import jan_ok
import unicodedata

# 1. 価格文字列（期待値は人が決めた正解。None は「価格として読んではいけない」）
price_cases = [("3,500円",3500),("¥20,800（税込）",20800),("１２，３４０円",12340),("1万2千円",12000),("1.5万円",15000),
  ("税込 ¥1,980 〜",1980),("0円",None),("価格未定",None),("123,400円(税込)",123400),("定価 ¥98,700",98700),
  ("在庫なし",None),("￥345,600",345600),("12,000 円",12000),("ポイント 1,000pt",None),("送料 ¥800",None)]
def op(t):
    p = Price.fromstring(t)
    return int(p.amount) if p.amount is not None else None
def pp_nfkc(t):
    p = Price.fromstring(unicodedata.normalize("NFKC", t)); return int(p.amount) if p.amount is not None else None
rows = {"自作 parse_price_guarded":parse_price_guarded, "price-parser":op, "price-parser(NFKC前処理)":pp_nfkc}
print("## 価格文字列")
for name,fn in rows.items():
    ok=wrong=miss=0
    bad=[]
    for t,exp in price_cases:
        try: got=fn(t)
        except Exception: got="ERR"
        if got==exp: ok+=1
        elif exp is None: wrong+=1; bad.append((t,got))     # 誤価格（最悪）
        else:
            miss+=1
            if got not in (None,): wrong+=1; bad.append((t,got))
            else: bad.append((t,got))
    print(f"{name}: 一致 {ok}/{len(price_cases)} / 誤った価格を返した {sum(1 for t,g in bad if g is not None and dict(price_cases)[t]!=g)} / 取りこぼし {sum(1 for t,g in bad if g is None)}")
    print("   不一致:", bad)

# 2. JAN検証
jan_cases=[("4549292229141",True),("4549292229142",False),("454929222914",False),("04549292229141",False),("４５４９２９２２２９１４１",False),("",False),("4548736145573",True)]
def st(c):
    try: return ean.is_valid(c) and len(c)==13
    except Exception: return False
print("## JAN")
for name,fn in {"自作 jan_ok":jan_ok,"python-stdnum":st}.items():
    print(name, [fn(c)==e for c,e in jan_cases].count(True),"/",len(jan_cases), [c for c,e in jan_cases if fn(c)!=e])
import itertools, random
random.seed(1); N=[ "".join(random.choice("0123456789") for _ in range(13)) for _ in range(20000)]
print("20000件の判定の差:", sum(jan_ok(c)!=st(c) for c in N))
t=time.time(); [jan_ok(c) for c in N]; a=time.time()-t; t=time.time(); [st(c) for c in N]; b=time.time()-t
print(f"速度 自作 {a*1000:.0f}ms / stdnum {b*1000:.0f}ms")

# 3. 商品名の曖昧一致（同一=True）
pairs=[("iPhone 17 Pro 256GB シルバー","iPhone 17 Pro 256GB ｼﾙﾊﾞｰ",True),("WH-1000XM5","WH1000XM5",True),
 ("SONY α7R V ILCE-7RM5","ソニー α7RV ILCE-7RM5 ボディ",True),("iPhone 17 Pro 256GB","iPhone 17 Pro 512GB",False),
 ("iPhone 17 Pro 256GB シルバー","iPhone 17 Pro 256GB ブラック",False),("GR IV","GR IV HDF",False),
 ("α7CR ブラック","α7CR シルバー",False),("Switch 2","Switch 2 マリオカートセット",False),("EOS R5 Mark II","EOS R5",False)]
def norm(s): return unicodedata.normalize("NFKC",s).lower().replace("-","").replace(" ","")
def own(a,b): return difflib.SequenceMatcher(None,norm(a),norm(b)).ratio()*100
print("## 商品名")
for name,fn in {"difflib":own,"rapidfuzz.ratio":lambda a,b:fuzz.ratio(norm(a),norm(b)),"rapidfuzz.token_set":lambda a,b:fuzz.token_set_ratio(unicodedata.normalize("NFKC",a),unicodedata.normalize("NFKC",b))}.items():
    for th in (80,90,95):
        fp=sum(1 for a,b,e in pairs if (fn(a,b)>=th) and not e); fn_=sum(1 for a,b,e in pairs if (fn(a,b)<th) and e)
        print(f"{name} 閾値{th}: 誤一致 {fp} / 取りこぼし {fn_}")
