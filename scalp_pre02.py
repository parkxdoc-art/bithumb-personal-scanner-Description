"""BITHUMB SCALP PRE-FLOW V0.2 LIGHT. Closed 15m candles; causal event study, live observation only."""
import csv,io,math,statistics,threading,time
from concurrent.futures import ThreadPoolExecutor,as_completed
from urllib.parse import parse_qs
from market_cycle03 import collect
from datetime import datetime
VERSION="BITHUMB SCALP PRE-FLOW V0.2 LIGHT"
S=900;D=86400
TURNOVER_MIN=300_000_000
HORIZONS=(4,8,16)
FACTORS={"A":"기준: 과열 전 완만한 상승","V":"A + 거래량 점진 증가","C":"A + 변동폭 축소","L":"A + 저점 상승","Q":"A + 윗꼬리 제한","R":"A + BTC 상대강도","VC":"A + 거래량 + 변동폭","VL":"A + 거래량 + 저점","VCL":"A + 거래량 + 변동폭 + 저점","VCLQ":"VCL + 캔들 품질","VCLR":"VCL + BTC 상대강도"}
LOCK=threading.Lock()
STATE=dict(status="idle",phase="대기",done=0,total=0,summary=[],rows=[],errors=[])
def patch(**kw):
    with LOCK:STATE.update(kw)
def avg(a):return statistics.fmean(a) if a else None
def pct(p,q):return 100*(p/q-1)
def net(p,q,f):return 100*(p/q*(1-f)/(1+f)-1)
def seq(by,t,n):
    a=[by.get(k) for k in range(t-n*S,t,S)]
    return a if all(r is not None for r in a) else None
def snapshot(by,btc,t,minimum):
    rr=seq(by,t,96)
    if not rr:return None,"history"
    turnover=sum(r[6] for r in rr)
    if turnover<TURNOVER_MIN:return None,"liquidity"
    last=rr[-1];p=last[4];hi=max(r[2] for r in rr[-9:-1])
    ret1=pct(p,rr[-5][4]);ret24=pct(p,rr[0][1]);ret4=pct(p,rr[-17][4])
    v4=avg([r[5] for r in rr[-5:-1]]);v20=avg([r[5] for r in rr[-21:-1]])
    if v4<=0 or v20<=0:return None,"zero_volume_base"
    a=last[5]/v4;b=last[5]/v20
    # Pre-breakout baseline: no completed breakout, no volume explosion, limited recent run-up.
    if not (0<ret1<=1.5 and -1<=ret4<=3 and p<=hi and b<2):return None,"no_setup"
    recent=rr[-8:];previous=rr[-16:-8]
    rng=lambda xs: pct(max(r[2] for r in xs),min(r[3] for r in xs))
    width=rng(recent);oldwidth=rng(previous)
    blocks=[rr[-12:-8],rr[-8:-4],rr[-4:]]
    vols=[avg([r[5] for r in xs]) for xs in blocks];lows=[min(r[3] for r in xs) for xs in blocks]
    def wick(r):
        return (r[2]-max(r[1],r[4]))/(r[2]-r[3]) if r[2]>r[3] else 0
    w=wick(last);spread=last[2]-last[3];loc=(p-last[3])/spread if spread>0 else 0
    longw=sum(wick(r)>=.5 for r in rr[-4:])
    br=seq(btc,t,5);btcret=pct(br[-1][4],br[0][4]) if br else None
    z=dict(signal_price=p,breakout_level=hi,support_level=min(r[3] for r in rr[-4:]),ret1_pct=ret1,ret4_pct=ret4,ret24_pct=ret24,volume_ratio4=a,volume_ratio20=b,volume_block1=vols[0],volume_block2=vols[1],volume_block3=vols[2],range2h_pct=width,previous_range2h_pct=oldwidth,low1=lows[0],low2=lows[1],low3=lows[2],upper_wick_pct=100*w,close_location_pct=100*loc,long_upper_wicks4=longw,btc1h_pct=btcret,relative1h_pct=ret1-btcret if btcret is not None else None,turnover24=turnover)
    z.update(V=vols[0]>0 and vols[0]<vols[1]<vols[2] and 1.1<=vols[2]/vols[0]<=1.8,C=oldwidth>0 and width<=3 and width<=.8*oldwidth,L=lows[0]<lows[1]<lows[2],Q=spread>0 and w<=.25 and loc>=.75 and longw<=1,R=btcret is not None and ret1>btcret)
    z.update(VC=z["V"] and z["C"],VL=z["V"] and z["L"],VCL=z["V"] and z["C"] and z["L"])
    z.update(VCLQ=z["VCL"] and z["Q"],VCLR=z["VCL"] and z["R"])
    z["score"]=sum(z[k] for k in ("V","C","L","Q","R"))
    return z,"signal"
def outcome(by,t,h):
    path=seq(by,t+h*S,h)
    if not path:return dict(complete=False)
    p=path[0][1];q=path[-1][4]
    z=dict(complete=True,entry_price=p,exit_price=q,gross=pct(q,p),net08=net(q,p,.0004),net50=net(q,p,.0025),mae=min(0,pct(min(r[3] for r in path),p)),mfe=max(0,pct(max(r[2] for r in path),p)))
    # Fixed net +1%/-1% diagnostic, stop-first when both levels touched within a 15m bar.
    f=.0004;fr=(1+f)/(1-f);sl=p*.99*fr;tp=p*1.01*fr
    exitp=q;reason="time";amb=False;mins=h*15
    for i,r in enumerate(path):
        op,hi,lo=r[1:4]
        if op<=sl:exitp=op;reason="stop_gap";mins=i*15;break
        if op>=tp:exitp=tp;reason="target_gap";mins=i*15;break
        if lo<=sl:exitp=sl;reason="stop";amb=hi>=tp;mins=(i+1)*15;break
        if hi>=tp:exitp=tp;reason="target";mins=(i+1)*15;break
    z.update(bracket_net08=net(exitp,p,f),bracket_reason=reason,ambiguous=amb,exit_minutes=mins)
    return z
def analyze(m,by,btc,start,cut,minimum,ctx):
    cv=dict(record_type="coverage_signal",market=m,eligible=0,past_complete=0,liquid=0,signal_anchors=0,**{f:0 for f in FACTORS})
    events=[];signals=[];oldest=min(by,default=cut);last={f:-10**12 for f in FACTORS}
    for t in range(start,cut-16*S+1,S):
        if oldest>t-14*D:continue
        cv["eligible"]+=1
        z,why=snapshot(by,btc,t,minimum)
        if why=="history":continue
        cv["past_complete"]+=1
        if why=="liquidity":continue
        cv["liquid"]+=1
        if not z:continue
        cv["signal_anchors"]+=1
        selected=[]
        for f in FACTORS:
            if f!="A" and not z[f]:continue
            if t-last[f]<16*S:continue
            last[f]=t;cv[f]+=1;selected.append(f)
            for h in HORIZONS:
                o=outcome(by,t,h)
                if o["complete"]:
                    # Future burst is outcome only, never part of entry selection.
                    future=[by[t+i*S] for i in range(h)]
                    burst=False
                    for i,r in enumerate(future):
                        prev=seq(by,t+i*S,20)
                        av=avg([x[5] for x in prev]) if prev else 0
                        if av>0 and r[5]>=2*av and r[4]>z["breakout_level"] and pct(r[4],z["signal_price"])>=1:
                            burst=True;break
                    o["future_burst"]=burst
                events.append(dict(z,record_type="event",market=m,ts=t,time=ctx["iso"](t),entry_ts=t,entry_time=ctx["iso"](t),factor=f,horizon=h,**o))
        if selected:signals.append(dict(z,record_type="signal",market=m,ts=t,time=ctx["iso"](t),selected="|".join(selected)))
    return cv,events,signals
def summarize(events,start,cut):
    out=[];mid=(start+cut)//2
    for scope in ("ALL","EARLY","LATE","BTC_UP","BTC_DOWN"):
        for f,label in FACTORS.items():
            for h in HORIZONS:
                rr=[r for r in events if r["factor"]==f and r["horizon"]==h and (scope=="ALL" or scope=="EARLY" and r["ts"]<mid or scope=="LATE" and r["ts"]>=mid or scope=="BTC_UP" and r["btc1h_pct"] is not None and r["btc1h_pct"]>=0 or scope=="BTC_DOWN" and r["btc1h_pct"] is not None and r["btc1h_pct"]<0)]
                vv=[r for r in rr if r["complete"]];ns=[r["net08"] for r in vv];ns50=[r["net50"] for r in vv];n=len(vv)
                trim=max(1,math.ceil(n*.05)) if n>=2 else 0
                out.append(dict(record_type="summary",scope=scope,cohort="COMPLETE",factor=f,label=label,horizon=h,signals=len(rr),valid=n,missing=len(rr)-n,coverage_pct=100*n/len(rr) if rr else None,signal_days=len({(r["entry_ts"]+9*3600)//D for r in rr}),unique_markets=len({r["market"] for r in rr}),net08=avg(ns),net50=avg(ns50),median08=statistics.median(ns) if ns else None,win08=100*sum(x>0 for x in ns)/n if n else None,trim08=avg(sorted(ns)[:-trim]) if trim else None,avg_mae=avg([r["mae"] for r in vv]),avg_mfe=avg([r["mfe"] for r in vv]),bracket_net08=avg([r["bracket_net08"] for r in vv]),bracket_stop_pct=100*sum(r["bracket_reason"].startswith("stop") for r in vv)/n if n else None,first15_stop_pct=100*sum(r["bracket_reason"].startswith("stop") and r["exit_minutes"]<=15 for r in vv)/n if n else None,ambiguous_count=sum(r["ambiguous"] for r in vv),future_burst_pct=100*sum(r["future_burst"] for r in vv)/n if n else None))
    return out
def universe(ctx):
    return sorted({r["market"] for r in ctx["api"]("market/all") if r["market"].startswith("KRW-") and r["market"]!="KRW-BTC" and r["market"][4:] not in ctx["STABLE"]})
def finish(ctx,meta,summary,rows,details,coverage,errors):
    allrows=[meta]+summary+rows+details+coverage+errors
    fields=list(dict.fromkeys(k for r in allrows for k in r));buf=io.StringIO();w=csv.DictWriter(buf,fieldnames=fields);w.writeheader();w.writerows(allrows)
    name="BITHUMB_SCALP_PRE_FLOW_V0_2_LIGHT_"+meta["mode"].upper()+"_"+(str(meta["days"])+"D_"+str(meta["universe"])+"M_"+meta["period"].upper()+"_" if meta["mode"]=="research" else "")+ctx["now"]().astimezone(ctx["KST"]).strftime("%Y%m%d%H%M")+".csv"
    patch(status="done",phase="완료",summary=summary,rows=rows if meta["mode"]=="live" else [],meta=meta,error_count=len(errors),errors=errors,csv_bytes=("\ufeff"+buf.getvalue()).encode(),csv_name=name,elapsed=meta["elapsed_seconds"])
def run(ctx,mode,days,precision,size,minimum):
    begin=time.monotonic();errors=[];coverage=[]
    try:
        markets=universe(ctx);total=len(markets)
        if not markets:raise RuntimeError("시장 목록 없음")
        if mode=="research" and size<total:markets=[markets[i*total//size] for i in range(size)]
        end=int(ctx["now"]().timestamp())
        if mode=="research":
            ref=int(datetime(2026,12,1,0,0,tzinfo=ctx["KST"]).timestamp());cut=ref-90*D if precision=="holdout" else ref;start=cut-days*D
            warm=15*D
        else:
            cut=end//S*S;start=cut;warm=2*D
        patch(phase="완료 15분봉 데이터 수집",total=len(markets),universe=len(markets),mode=mode)
        btc,bc=collect("KRW-BTC",15,cut,start-warm,ctx,repair_limit=4 if mode=="research" else 1)
        coverage.append(dict(record_type="coverage",market="KRW-BTC",**bc))
        events=[];signals=[];hits=[]
        def fetch(m):
            if mode=="research":
                by,cv=collect(m,15,cut,start-warm,ctx,repair_limit=4)
                cv2,ev,sg=analyze(m,by,btc,start,cut,minimum,ctx)
                return dict(record_type="coverage",market=m,**cv),cv2,ev,sg,None
            # 200 actual candles are sufficient for 96+4 preceding intervals. 
            by={r[0]:r for r in ctx["candles"](m,15,cut,200) if ctx["r131valid"](r)}
            z,why=snapshot(by,btc,cut,minimum)
            hit=None
            if z and z["V"] and (z["C"] or z["L"]) and z["score"]>=3:
                hit=dict(z,grade="STRONG WATCH" if z["VCL"] and z["score"]>=4 else "WATCH",reason="점진 거래량 증가 및 가격 안정 · "+str(z["score"])+"/5",signal_ts=cut)
            if hit:
                # Require 14 observed calendar days, using daily bars only for candidates.
                dr=ctx["candles"](m,1440,cut,20)
                if not any(ctx["r131valid"](r) and r[0]<=cut-14*D for r in dr):hit=None;why="listing_history_missing"
                else:why="candidate"
            return dict(record_type="coverage",market=m,bars=len(by),status=why),None,[],[],hit
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs={pool.submit(fetch,m):m for m in markets}
            for f in as_completed(jobs):
                m=jobs[f]
                try:
                    c,d,ev,sg,hit=f.result();coverage.append(c)
                    if d:coverage.append(d)
                    events.extend(ev);signals.extend(sg)
                    if hit:hits.append(dict(hit,market=m,record_type="candidate",signal_time=ctx["iso"](hit["signal_ts"])))
                except Exception as e:
                    errors.append(dict(record_type="error",market=m,error=str(e)))
                    coverage.append(dict(record_type="coverage",market=m,status="error"))
                with LOCK:STATE["done"]+=1;STATE["error_count"]=len(errors)
        summary=[];rows=[]
        if mode=="research":
            patch(phase="개별 조건별 수익률·손절 위험 집계")
            summary=summarize(events,start,cut)
        else:
            patch(phase="후보 현재가 확인",done=0,total=len(hits))
            for i in range(0,len(hits),40):
                group=hits[i:i+40];quotes={}
                try:quotes={r["market"]:r for r in ctx["api"]("ticker",markets=",".join(r["market"] for r in group))}
                except Exception as e:errors.append(dict(record_type="error",error=str(e)))
                at=int(ctx["now"]().timestamp())
                for r in group:
                    a=dict(r,quote_status="missing",observed_at=ctx["iso"](at))
                    try:
                        q=quotes[r["market"]];p=float(q["trade_price"]);ts=int(q.get("trade_timestamp") or q["timestamp"])//1000
                        if not math.isfinite(p) or p<=0 or not 0<=at-ts<=120:raise ValueError("현재가 지연")
                        drift=pct(p,r["signal_price"])
                        a.update(current_price=p,drift_pct=drift,quote_status="ok" if -.5<=drift<=.5 and p>=r["support_level"] and p<=r["breakout_level"] else "price_guard")
                    except Exception as e:a["quote_error"]=str(e)
                    signals.append(dict(a,record_type="quote_audit"))
                    if a["quote_status"]=="ok":rows.append(a)
                    with LOCK:STATE["done"]+=1
            if int(ctx["now"]().timestamp())//S*S!=cut:raise RuntimeError("검색 중 15분봉 경계 변경: 재검색")
            rows.sort(key=lambda r:(r["grade"]!="STRONG WATCH",-r["score"],r["market"]))
        cv=[r for r in coverage if r["record_type"]=="coverage_signal"]
        meta=dict(record_type="settings",version=VERSION,mode=mode,days=days,period=precision,universe=len(markets),total_universe=total,start=ctx["iso"](start),end=ctx["iso"](cut),eligible=sum(r["eligible"] for r in cv),past_complete=sum(r["past_complete"] for r in cv),signal_anchors=sum(r["signal_anchors"] for r in cv),turnover_min=minimum,elapsed_seconds=round(time.monotonic()-begin,1),notes="15m actual closed bars; strict prior96, no synthetic candles; repair limit4 historical; 14d observed history, current listed KRW universe. Fixed 24h turnover >=300m. A 0<1h return<=1.5%, -1<=4h return<=3%, close <= preceding8-bar high, latest volume <2x prior20. V three successive 4-bar average volumes rising, last/first 1.1-1.8; C recent8 range <=3% and <=80% previous8 range; L three 4-bar minimum lows strictly rising; Q latest upper wick <=25%, close location >=75%, at most one upper wick >=50% over last4; R coin1h>BTC1h. VCL and other combinations. Future burst outcome only: within horizon volume >=2x prior20 and close above original 2h high and >=1% above signal close. Next-open entry, 1/2/4h exit, fee .08/.50 roundtrip, zero slippage, net +/-1% bracket at .08 with conservative stop-first. Per-factor per-market 4h cooldown, overlapping across markets, not portfolio, no daily cap. Live WATCH V and C or L plus score>=3, STRONG VCL plus score>=4; quote <=120s, drift +/-0.5%, no close beyond signal high or below recent4 low; live guard not simulated. Fixed date periods already used in prior research, not independent holdout; survivorship and missing bars. Research only, no BUY/order.")
        finish(ctx,meta,summary,rows,events+signals,coverage,errors)
    except Exception as e:patch(status="error",phase="실패",errors=errors+[dict(error=str(e))],error_count=len(errors)+1)
def start_job(ctx,mode,days,precision,size,minimum):
    with LOCK:
        if STATE["status"]=="running":return False
        STATE.clear();STATE.update(status="running",phase="준비",scan_id=str(time.time_ns()),done=0,total=0,summary=[],rows=[],errors=[],mode=mode,error_count=0)
    threading.Thread(target=run,args=(ctx,mode,days,precision,size,minimum),daemon=True).start()
    return True
HTML=r"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BITHUMB SCALP PRE-FLOW V0.2 LIGHT</title><style>
*{box-sizing:border-box}[hidden]{display:none!important}body{max-width:900px;margin:auto;padding:14px;background:#f5f8f7;color:#172a23;font:14px/1.6 system-ui}section,article{background:white;border:1px solid #d7e3dd;border-radius:12px;margin:12px 0;padding:14px}h1{font-size:23px}h2{font-size:17px}small{display:block;color:#53645d}button,a,select{font:inherit;border:1px solid #a8bfb3;border-radius:8px;padding:10px;background:white;color:#176345;text-decoration:none;display:inline-block;margin:4px 0}button{background:#176345;color:white;width:100%}button:disabled{opacity:.5}progress{width:100%}pre{white-space:pre-wrap;color:#b33b39}.scroll{overflow:auto}table{border-collapse:collapse;white-space:nowrap;width:100%;font-size:12px}td,th{padding:7px;border-bottom:1px solid #ddd;text-align:right}td:first-child,th:first-child{text-align:left}
</style><h1>BITHUMB SCALP PRE-FLOW V0.2 LIGHT</h1><small>단타 재연구 · 급등 이전 선행 움직임 · 실제 주문 없음</small><a href="/live32">← 통합 LIVE</a> <a href="/scalpflow01">이전 돌파 연구판</a>
<section><label>모드 <select id="mode"><option value="research">백테스트</option><option value="live">실시간 WATCH 관찰</option></select></label><div id="research"><label>기간 <select id="days"><option value="15">15일</option><option value="30">30일</option></select></label> <label>종목 <select id="size"><option value="40">40종목</option><option value="80" selected>80종목</option></select></label> <label>구간 <select id="precision"><option value="holdout">이전 (9/2 이전)</option><option value="recent">최근 (12/1 이전)</option></select></label></div><p><strong>24시간 거래대금 3억원 이상 (고정)</strong></p><button id="go">검증 시작</button><p id="phase">대기</p><progress id="bar" max="1" value="0"></progress><p id="audit"></p><pre id="errors"></pre><small>완료 15분봉 기준. 1h 0~1.5% 상승, 4h -1~+3%, 직전 2h 고가 미돌파 및 최근 거래량 2배 미만. 거래량 점진 증가·변동폭 축소·저점 상승·윗꼬리·BTC 상대강도 개별 비교. 연속96봉 및 14일 관측 이력 필수, 누락 재조회 최대4회. 실시간 전체 KRW, WATCH/STRONG WATCH만.</small></section>
<section id="summarybox"><h2>연구 결과</h2><label>구간 <select id="scope"><option>ALL</option><option>EARLY</option><option>LATE</option><option>BTC_UP</option><option>BTC_DOWN</option></select></label><label>보유 <select id="h"><option value="4">1시간</option><option value="8" selected>2시간</option><option value="16">4시간</option></select></label><div class="scroll"><table id="summary"></table></div><small>순수익 왕복0.08/0.50%. 고정시간 청산과 별도 +1/-1% 순수익 기준 청산(0.08%) 비교. 동일 15분봉 내 양쪽 도달 시 손절 우선. 5분 손절 여부는 알 수 없음. 후속 돌파는 보유시간 내 거래량 2배 이상·기존 2h 고가 상향 종가·신호가 대비 1% 이상 상승 동시 충족 비율. 4시간 중복 제한은 종목·유형별, 일일 거래 상한 미적용.</small></section><section id="livebox" hidden><h2>실시간 관찰 후보</h2><div id="results"></div><small>WATCH는 거래량 증가 + 변동폭 축소 또는 저점 상승, 3/5 이상. STRONG은 거래량·변동폭·저점 모두 충족 및 4/5 이상. 현재가 추격 제한 ±0.5%. 매수 추천이 아니며 수익성 미검증.</small></section><a id="csv" hidden>통합 CSV 받기</a>
<script>
const $=x=>document.getElementById(x);let loaded=null,busy=false,starting=false,data=[],rows=[];
const fmt=(x,n=2)=>typeof x==='number'&&Number.isFinite(x)?x.toLocaleString('ko-KR',{maximumFractionDigits:n}):'—';
function node(t,s){let e=document.createElement(t);if(s!==undefined)e.textContent=s;return e}
function table(head,rs){let h=$('summary');h.replaceChildren();[head,...rs].forEach((r,i)=>{let tr=node('tr');r.forEach(v=>tr.append(node(i?'td':'th',v)));h.append(tr)})}
function draw(){let h=+$('h').value,s=$('scope').value;let rs=data.filter(r=>r.scope===s&&r.horizon===h);table(['유형','유효/전체','순0.08%','순0.50%','중앙값','승률%','상위5%제외','최대불리 평균','±1% 청산 순수익','손절%','첫15분 손절%','후속 돌파+1% 비율%','동시도달'],rs.map(r=>[r.label,r.valid+'/'+r.signals,fmt(r.net08),fmt(r.net50),fmt(r.median08),fmt(r.win08),fmt(r.trim08),fmt(r.avg_mae),fmt(r.bracket_net08),fmt(r.bracket_stop_pct),fmt(r.first15_stop_pct),fmt(r.future_burst_pct),r.ambiguous_count]));let out=$('results');out.replaceChildren();if(!rows.length)out.textContent='관찰 후보 없음';for(let r of rows){let a=node('article');a.append(node('h3',r.market+' · '+r.grade),node('p',r.reason),node('p','조회가 '+fmt(r.current_price,8)+'원 · 기준 종가 '+fmt(r.signal_price,8)+'원'),node('p','선행 징후 '+r.score+'/5 · 거래량 '+fmt(r.volume_ratio20)+'배 · 2h 변동폭 '+fmt(r.range2h_pct)+'%'),node('p','거래량 증가 '+(r.V?'✓':'–')+' · 폭 축소 '+(r.C?'✓':'–')+' · 저점 상승 '+(r.L?'✓':'–')+' · 윗꼬리 '+(r.Q?'✓':'–')+' · 상대강도 '+(r.R?'✓':'–')),node('p','1h '+fmt(r.ret1_pct)+'% · BTC '+fmt(r.btc1h_pct)+'% · 24h '+fmt(r.ret24_pct)+'%'),node('small',r.signal_time+' 신호 / '+r.observed_at+' 조회'));out.append(a)}}
function mode(){let live=$('mode').value==='live';$('research').hidden=live;$('go').textContent=live?'전체 KRW 관찰 시작':'검증 시작'}
$('mode').onchange=mode;$('scope').onchange=$('h').onchange=draw;mode();
async function poll(){if(busy||starting)return;busy=true;try{let r=await fetch('/scalppre02/status',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);let s=await r.json();for(let k of ['go','mode','days','size','precision'])$(k).disabled=s.status==='running';$('phase').textContent=s.phase+' '+s.done+'/'+s.total;$('bar').max=Math.max(1,s.total);$('bar').value=s.done;$('audit').textContent='대상 '+(s.universe??'—')+' · 오류 '+(s.error_count||0)+' · '+(s.elapsed??'—')+'초';$('errors').textContent=(s.error_preview||[]).map(e=>(e.market||'')+' '+e.error).join('\n');if(s.status==='done'&&loaded!==s.scan_id){let rr=await fetch('/scalppre02/results',{cache:'no-store'});if(!rr.ok)throw Error('결과 HTTP '+rr.status);let d=await rr.json();if(d.scan_id!==s.scan_id)return;loaded=s.scan_id;data=d.summary;rows=d.rows;$('summarybox').hidden=d.meta.mode==='live';$('livebox').hidden=d.meta.mode!=='live';draw();$('csv').href='/scalppre02/csv?scan_id='+encodeURIComponent(loaded);$('csv').hidden=false;if(d.meta.mode==='research')$('audit').textContent+=' · 연속봉 '+d.meta.past_complete+'/'+d.meta.eligible+' · 선행 후보 '+d.meta.signal_anchors}}catch(e){$('phase').textContent=e.message}finally{busy=false}}
$('go').onclick=async()=>{if(busy||starting)return;starting=true;$('go').disabled=true;try{let q=['mode','days','size','precision'].map(k=>k+'='+encodeURIComponent($(k).value)).join('&');let r=await fetch('/scalppre02/start?'+q,{method:'POST'});if(!r.ok||!(await r.json()).started)throw Error('검색 실행 중 또는 설정 오류');loaded=null;data=[];rows=[];draw();$('csv').hidden=true}catch(e){$('phase').textContent=e.message}finally{starting=false;poll()}};poll();setInterval(poll,2000);
</script></html>"""
def handle(h,u,ctx,post=False):
    p=u.path
    if not(p=="/scalppre02" or p.startswith("/scalppre02/")):return False
    q=parse_qs(u.query)
    if post and p=="/scalppre02/start":
        mode=q.get("mode",["research"])[0];days=q.get("days",["15"])[0];size=q.get("size",["80"])[0];precision=q.get("precision",["holdout"])[0];minimum=q.get("minimum",[str(TURNOVER_MIN)])[0]
        if mode not in ("research","live") or days not in ("15","30") or size not in ("40","80") or precision not in ("holdout","recent") or minimum!=str(TURNOVER_MIN):h.js({"error":"invalid options"},400)
        else:h.js({"started":start_job(ctx,mode,int(days),precision,int(size),int(minimum))})
    elif not post and p=="/scalppre02":h.send(HTML,"text/html; charset=utf-8")
    elif not post and p=="/scalppre02/status":
        with LOCK:
            d={k:v for k,v in STATE.items() if k not in ("summary","rows","errors","meta","csv_bytes")};d["error_preview"]=STATE["errors"][:8]
        h.js(d)
    elif not post and p=="/scalppre02/results":
        with LOCK:d=dict(scan_id=STATE.get("scan_id"),summary=STATE["summary"],rows=STATE["rows"],meta=STATE.get("meta",{}))
        h.js(d)
    elif not post and p=="/scalppre02/csv":
        with LOCK:
            ok=STATE["status"]=="done" and q.get("scan_id",[""])[0]==STATE.get("scan_id");b=STATE.get("csv_bytes");name=STATE.get("csv_name")
        if not ok or not b:h.js({"error":"scan again"},409)
        else:h.send(b,"text/csv; charset=utf-8",filename=name)
    else:h.js({"error":"not found"},404)
    return True
