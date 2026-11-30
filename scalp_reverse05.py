"""SCALP REVERSE V0.5 LIGHT: paired causal T415 candidate audit; no orders."""
import csv,io,math,statistics,threading,time
from concurrent.futures import ThreadPoolExecutor,as_completed
from urllib.parse import parse_qs
from market_cycle03 import collect,validmap,net,med
VERSION="BITHUMB SCALP REVERSE V0.5 LIGHT"
H=3600;D=86400;S=14400
LOCK=threading.Lock()
STATE=dict(status="idle",phase="대기",done=0,total=0,summary=[],details=[],errors=[])
LABELS={"C2":"꼬리 70% / 돌파 2%","C1":"꼬리 70% / 돌파 1%"}
EXITS={"A":"전량 +1%","B":"전량 +2%","C":"전량 +3%","D":"+1% 70% / +3% 30%"}
def patch(**kw):
    with LOCK:STATE.update(kw)
def pct(a,b):return 100*(a/b-1)
def seq(by,t,n,step=H):
    rr=[by.get(k) for k in range(t-n*step,t,step)]
    return rr if all(r is not None for r in rr) else None
def shape(r):
    if r is None:return None
    o,h,l,c=r[1:5];span=h-l
    if span<=0 or 100*span/o<.3:
        return dict(doji=False,wick=False,dragon=False,grave=False,body=None,lower=None,upper=None,loc=None)
    body=abs(c-o)/span;lower=(min(o,c)-l)/span;upper=(h-max(o,c))/span;loc=(c-l)/span
    return dict(doji=body<=.10,wick=lower>=.50 and lower>=2*body and loc>=.65,
        dragon=body<=.10 and lower>=.60 and upper<=.15,
        grave=body<=.10 and upper>=.60 and lower<=.15,body=body,lower=lower,upper=upper,loc=loc)
def setup_cached(by,b,ctx):
    why,s=ctx["trend21setup"](by,b,S)
    if not s:return None
    four=seq(by,b,3,S)
    w=max((shape(r)["lower"] for r in four if shape(r)["wick"]),default=0.) if four else None
    return s,w
def first_confirm(raw,t):
    rr=seq(raw,t,4)
    if not rr:return None
    last=rr[-1];avg=statistics.fmean(r[5] for r in rr[:-1])
    return bool(avg>0 and last[4]>last[1] and last[4]>rr[-2][2] and last[5]/avg>=1.2)
def aggregate(rr):
    return (rr[0][0],rr[0][1],max(r[2] for r in rr),min(r[3] for r in rr),rr[-1][4],sum(r[5] for r in rr),sum(r[6] for r in rr))
def verified_window(by,raw,t,step):
    # Full 4h lower-resolution series and exact hourly OHLCV consistency (tolerances only for rounding).
    rr=[by.get(k) for k in range(t,t+4*H,step)]
    if any(r is None for r in rr):return None,"missing"
    n=H//step
    for i in range(4):
        hourly=raw.get(t+i*H)
        if hourly is None:return None,"hour_missing"
        a=aggregate(rr[i*n:(i+1)*n])
        if not all(math.isclose(x,y,rel_tol=1e-7,abs_tol=.01 if j==6 else 1e-9) for j,(x,y) in enumerate(zip(a,hourly))):return None,"mismatch"
    return rr,"ok"
def simulate(rr,p,step,method):
    # Prices are converted to net returns including both fees. Weighted net = proceeds / total entry cost - 1.
    # Track all feasible exit outcomes under intrabar uncertainty; never assume a favorable order.
    # Live state: (remaining fraction, realized contribution); partial fill normally has fixed +1% net.
    # Opening gaps execute at open proxy. A partial target at an intrabar touch executes at threshold.
    live={(1.,0.)};done=[]
    tp={"A":1.,"B":2.,"C":3.,"D":3.}[method]
    for i,r in enumerate(rr):
        op,hi,lo,cl=[net(v,p) for v in r[1:5]]
        nxt=set();minutes=(i+1)*step//60
        for rem,real in live:
            stop=-1. if rem==1. else 0.
            if op<=stop:
                done.append((real+rem*op,"STOP_GAP" if rem==1. else "BE_GAP",i*step//60));continue
            if method=="D" and rem==1. and op>=1.:
                real=.7*op;rem=.3;stop=0.
                if op>=3.:
                    done.append((real+rem*op,"TP2_GAP",i*step//60));continue
            elif op>=tp:
                done.append((real+rem*op,"TP2_GAP" if method=="D" else "TARGET_GAP",i*step//60));continue
            if method!="D" or rem<1.:
                if lo<=stop:done.append((real+rem*stop,"STOP" if rem==1. else "BE",minutes))
                if hi>=tp:done.append((real+rem*tp,"TP2" if method=="D" else "TARGET",minutes))
                if lo>stop and hi<tp:nxt.add((rem,real))
                continue
            # D: before first partial. Stop can happen before the first target.
            if lo<=-1.:done.append((-1.,"STOP",minutes))
            if hi<1.:
                if lo>-1.:nxt.add((1.,0.))
                continue
            # TP1 reached before initial stop is feasible. Afterwards the remainder stop is net breakeven.
            if lo<=0.:done.append((.7,"TP1_BE",minutes))
            if hi>=3.:done.append((1.6,"TP2",minutes))
            elif cl>0.:
                # A low before TP1 may be followed by a close above BE; if initial stop was hit,
                # surviving without BE requires TP1 before low, which would trigger BE. So no live branch then.
                if lo>-1.:nxt.add((.3,.7))
            # If close <=0 after TP1 and TP2 not reached, BE is already included above.
        live=nxt
        if not live:break
    if live:
        close=net(rr[-1][4],p)
        for rem,real in live:done.append((real+rem*close,"TIME_PARTIAL" if rem<1. else "TIME",len(rr)*step//60))
    if not done:raise ValueError("exit simulation has no feasible outcome")
    worst=min(done,key=lambda v:(v[0],v[2]));best=max(done,key=lambda v:(v[0],-v[2]))
    # Same returns with distinct time/reason are not P&L ambiguity.
    return dict(net=worst[0],best=best[0],ambiguous=not math.isclose(worst[0],best[0],abs_tol=1e-9),
        reason=worst[1],end_min=worst[2])
def results_for(rr,p,step,prefix):
    out={}
    for method in EXITS:
        z=simulate(rr,p,step,method)
        out.update({prefix+method+"_"+k:v for k,v in z.items()})
    return out
def precise(m,raw,t,hour,ctx):
    out={}
    # 15m first: fewer missing windows. Request 5m only when 15m unavailable or price ordering unresolved.
    fifteen=None;five=None
    try:
        by=validmap(ctx["candles"](m,15,t+4*H,16),ctx)
        fifteen,status=verified_window(by,raw,t,900);out["fine15_status"]=status
    except Exception as e:out.update(fine15_status="error",fine15_error=str(e))
    p=hour[0][1]
    if fifteen:out.update(results_for(fifteen,p,900,"m15_"))
    if not fifteen or any(out.get("m15_"+k+"_ambiguous") for k in EXITS):
        try:
            by=validmap(ctx["candles"](m,5,t+4*H,48),ctx)
            five,status=verified_window(by,raw,t,300);out["fine5_status"]=status
        except Exception as e:out.update(fine5_status="error",fine5_error=str(e))
    else:out["fine5_status"]="not_needed"
    if five:
        out.update(results_for(five,p,300,"m5_"))
        if not fifteen:
            fifteen=[aggregate(five[i:i+3]) for i in range(0,48,3)]
            out.update(results_for(fifteen,p,900,"m15_"));out["fine15_status"]="ok_aggregated"
    # The four exit methods share one resolution on each case; do not pool fine results with hourly.
    chosen="m5_" if five else "m15_" if fifteen else None
    if chosen:
        out["fine_source"]="5m" if five else "15m"
        for k,v in list(out.items()):
            if k.startswith(chosen):out["fine_"+k[len(chosen):]]=v
    return out
def evaluate(m,start,cut,anchor,ctx,precision):
    cut4=(cut-anchor)//S*S+anchor
    by,cov=collect(m,240,cut4,start-16*D-S,ctx,repair_limit=0)
    c=dict(record_type="coverage",market=m,**cov,setup_hours=0,setup_boundaries=0,hour_bars=0,confirm_unknown=0,raw_buy=0,fine_requested=0)
    if not by:return [],c
    oldest=min(by);possible=[];cache={}
    for t in range(start,cut,H):
        if oldest+S>t-14*D:continue
        b=(t-H-anchor)//S*S+anchor
        if b not in cache:cache[b]=setup_cached(by,b,ctx)
        s=cache[b]
        if s is not None and s[1] is not None and s[1]>=.7:possible.append((t,s))
    c["setup_hours"]=len(possible);c["setup_boundaries"]=len(cache)
    if not possible:return [],c
    early=possible[0][0]-4*H
    raw=validmap(ctx["candles"](m,60,cut,200,pages=math.ceil((cut-early)/H/200)),ctx)
    c["hour_bars"]=len(raw);rows=[];next_allowed={k:0 for k in LABELS}
    for t,(s,w) in possible:
        ok=first_confirm(raw,t)
        if ok is None:c["confirm_unknown"]+=1;continue
        if not ok:continue
        body=pct(raw[t-H][4],raw[t-H][1])
        if body>2:continue
        c["raw_buy"]+=1
        passed={"C2":True,"C1":body<=1}
        selected=[]
        for k,v in passed.items():
            if v and t>=next_allowed[k]:
                next_allowed[k]=t+D;selected.append(k)
        if not selected:continue
        z=dict(record_type="detail",market=m,ts=t,time=ctx["iso"](t),wick4_max_ratio=w,body_pct=body,down_bars=s["down_bars"])
        z.update({"selected_"+k:k in selected for k in LABELS})
        hour=seq(raw,t+4*H,4) if t+4*H<=cut else None
        if hour:
            p=hour[0][1];z.update(entry_price=p,outcome_status="ok",**results_for(hour,p,H,"h_"))
            if precision=="fine":
                c["fine_requested"]+=1;z.update(precise(m,raw,t,hour,ctx))
        else:z["outcome_status"]="censored" if t+4*H>cut else "missing"
        rows.append(z)
    c["fine5_ok"]=sum(r.get("fine_source")=="5m" for r in rows)
    c["fine15_ok"]=sum(r.get("fine_source")=="15m" for r in rows)
    return rows,c
def summarize(rows,start,cut):
    out=[];split=start+(cut-start)*2//3
    for scope in ("ALL","EARLY","LATE"):
        base=[r for r in rows if scope=="ALL" or (r["ts"]<split)==(scope=="EARLY")]
        for key,label in LABELS.items():
            rs=[r for r in base if r["selected_"+key]]
            for resolution,prefix in (("1h","h_"),("fine","fine_")):
                for method,name in EXITS.items():
                    pref=prefix+method+"_";ok=[r for r in rs if pref+"net" in r];v=[r[pref+"net"] for r in ok]
                    best=[r[pref+"best"] for r in ok];daily={}
                    for r in rs:daily[r["time"][:10]]=daily.get(r["time"][:10],0)+1
                    wins=[a for a in v if a>1e-9];losses=[a for a in v if a<-1e-9]
                    z=dict(record_type="summary",scope=scope,rule=key,label=label,exit_method=method,exit_label=name,resolution=resolution,
                        signals=len(rs),valid=len(ok),missing=len(rs)-len(ok),max_daily=max(daily.values(),default=0),
                        mean_net=statistics.fmean(v) if v else None,median_net=med(v),best_mean=statistics.fmean(best) if best else None,
                        win_pct=100*len(wins)/len(v) if v else None,wins=len(wins),losses=len(losses),flat=len(v)-len(wins)-len(losses),
                        profit_factor=sum(wins)/-sum(losses) if losses else None,ambiguous=sum(r[pref+"ambiguous"] for r in ok),
                        median_exit_min=med([r[pref+"end_min"] for r in ok]),worst_net=min(v,default=None),
                        stop_count=sum(r[pref+"reason"] in ("STOP","STOP_GAP") for r in ok),
                        target_count=sum(r[pref+"reason"] in ("TARGET","TARGET_GAP","TP2","TP2_GAP") for r in ok),
                        partial_or_be_count=sum(r[pref+"reason"] in ("TP1_BE","BE","BE_GAP","TIME_PARTIAL") for r in ok),
                        time_count=sum(r[pref+"reason"]=="TIME" for r in ok),
                        fine5_count=sum(r.get("fine_source")=="5m" for r in ok) if resolution=="fine" else None,
                        fine15_count=sum(r.get("fine_source")=="15m" for r in ok) if resolution=="fine" else None)
                    out.append(z)
    return out
def run(ctx,days,mode,precision):
    begin=time.monotonic()
    try:
        end=int(ctx["now"]().timestamp());p4=ctx["candles"]("KRW-BTC",240,end,8,latest=True);ph=ctx["candles"]("KRW-BTC",60,end,8,latest=True)
        if len(p4)<2 or len(ph)<2:raise ValueError("BTC 봉 경계 부족")
        anchor=p4[-1][0]%S;ha=ph[-1][0]%H
        if anchor%H!=ha:raise ValueError("시간봉 경계 불일치")
        cut=(end-ha)//H*H+ha;start=cut-days*D
        if not any(r[0]==cut-H and ctx["r131valid"](r) for r in ph):raise ValueError("BTC 완료봉 부족")
        markets=sorted({r["market"] for r in ctx["api"]("market/all") if r["market"].startswith("KRW-") and r["market"][4:] not in ctx["STABLE"] and r["market"]!="KRW-BTC"})
        total=len(markets)
        if mode=="sample" and total>80:markets=[markets[i*total//80] for i in range(80)]
        if not markets:raise ValueError("시장 목록 없음")
        patch(phase="4h 꼬리 선별 → 1h 청산 비교" + (" → 정밀검증" if precision=="fine" else ""),total=len(markets),universe=len(markets),days=days,mode=mode)
        rows=[];coverage=[];errors=[]
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs={pool.submit(evaluate,m,start,cut,anchor,ctx,precision):m for m in markets}
            for f in as_completed(jobs):
                m=jobs[f]
                try:rr,c=f.result();rows.extend(rr);coverage.append(c)
                except Exception as e:errors.append(dict(record_type="error",market=m,error=repr(e)))
                with LOCK:STATE["done"]+=1;STATE["error_count"]=len(errors)
        rows.sort(key=lambda r:(r["ts"],r["market"]));summary=summarize(rows,start,cut)
        meta=dict(record_type="settings",version=VERSION,days=days,mode=mode,precision=precision,universe=len(markets),total_universe=total,start=ctx["iso"](start),end=ctx["iso"](cut),
            raw_signals=sum(r.get("raw_buy",0) for r in coverage),selected_signals=len(rows),c1_signals=sum(r["selected_C1"] for r in rows),c2_signals=sum(r["selected_C2"] for r in rows),
            fee_per_side_pct=.04,fee_roundtrip_pct=.08,max_hold_hours=4,elapsed_seconds=round(time.monotonic()-begin,1),
            notes="C1/C2 independent 24h cooldown same as V0.4; prefilter wick >=70 before hourly collection. A/B/C full net targets 1/2/3 and stop -1; D 70% net +1, 30% net +3, after TP1 remaining net BE. Opening gap proxy, intrabar thresholds exact, feasible adverse/favorable bounds, 4h close time exit. FAST 1h; FINE 15m first then 5m if missing or ambiguous; common fine resolution per case, no mixed hourly fallback in fine summary. Entire 4h coverage required; no slippage; no tick/lot rounding; current listed universe; not portfolio.")
        allrows=[meta]+summary+rows+coverage+errors
        fields=list(dict.fromkeys(k for r in allrows for k in r));b=io.StringIO();w=csv.DictWriter(b,fieldnames=fields);w.writeheader();w.writerows(allrows)
        name="BITHUMB_SCALP_REVERSE_V0_5_LIGHT_"+str(days)+"D_"+mode.upper()+"_"+precision.upper()+"_"+ctx["now"]().astimezone(ctx["KST"]).strftime("%Y%m%d%H%M")+".csv"
        patch(status="done",phase="완료",summary=summary,meta=meta,errors=errors,error_count=len(errors),csv_bytes=("\ufeff"+b.getvalue()).encode(),csv_name=name,elapsed=round(time.monotonic()-begin,1))
    except Exception as e:patch(status="error",phase="실패",errors=[dict(error=repr(e))],error_count=1)
def start(ctx,days,mode,precision):
    with LOCK:
        if STATE["status"]=="running":return False
        STATE.clear();STATE.update(status="running",phase="준비",done=0,total=0,summary=[],errors=[],error_count=0,scan_id=str(time.time_ns()))
    threading.Thread(target=run,args=(ctx,days,mode,precision),daemon=True).start();return True
HTML=r"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BITHUMB SCALP REVERSE V0.5 LIGHT</title><style>
*{box-sizing:border-box}[hidden]{display:none!important}body{max-width:900px;margin:auto;padding:14px;background:#f5f8f7;color:#172a23;font:14px/1.6 system-ui}section{background:white;border:1px solid #d7e3dd;border-radius:12px;margin:12px 0;padding:14px}h1{font-size:23px}h2{font-size:17px}small{display:block;color:#53645d}button,a,select{font:inherit;border:1px solid #a8bfb3;border-radius:8px;padding:10px;background:white;color:#176345;text-decoration:none;display:inline-block;margin:4px 0}button{background:#176345;color:white;width:100%}button:disabled{opacity:.5}progress{width:100%}pre{white-space:pre-wrap;color:#b33b39}.scroll{overflow:auto}table{border-collapse:collapse;white-space:nowrap;width:100%;font-size:12px}td,th{padding:7px;border-bottom:1px solid #ddd;text-align:right}td:first-child,th:first-child{text-align:left}</style>
<h1>BITHUMB SCALP REVERSE V0.5 LIGHT</h1><small>C1/C2 진입 고정 · 4가지 청산 비교 · 고속 기본 · 자동 주문 없음</small><a href="/live29">← 통합 LIVE</a>
<section><label>기간 <select id="days"><option value="30">30일</option><option value="90">90일</option></select></label> <label>대상 <select id="mode"><option value="sample">80종목</option><option value="all">전체 KRW 알트</option></select></label><label>검증 <select id="precision"><option value="fast">고속 (1h)</option><option value="fine">정밀 (15m 우선 / 필요시 5m)</option></select></label><button id="go">청산 방식 비교 시작</button><p id="phase">대기</p><progress id="bar" max="1" value="0"></progress><p id="info"></p><pre id="errors"></pre><small>C1/C2 진입 조건 및 각 24h 중복 제한 유지. 4h 아랫꼬리 70% 후보만 1h 조회. A 전량 +1%, B +2%, C +3%, D +1% 70% / +3% 30%; 초기 -1%, D 1차 익절 후 잔량 수수료 포함 본절. 모든 수치는 순수익 기준. 최대 4h, 미도달은 마지막 종가. 동봉 순서 불명확 시 가능한 불리한/유리한 결과 각각 기록. 고속 1h, 정밀 15m 우선 및 필요시 5m; 동일 사례 4방식 비교. 왕복 0.08%, 슬리피지·호가단위 미반영, 실제 주문 없음.</small></section>
<section><h2>청산 방식별 결과</h2><label>기간 구분 <select id="scope"><option>ALL</option><option>EARLY</option><option>LATE</option></select></label> <label>봉 기준 <select id="h"><option value="1h">고속 1h</option><option value="fine">정밀 검증</option></select></label><div class="scroll"><table id="summary"></table></div><small>EARLY 앞 2/3, LATE 뒤 1/3. 보수/유리 평균은 봉 내부 순서 불확실성 범위. 정밀 데이터가 없는 사례는 정밀 표에서 제외. 같은 진입의 네 청산 비교이며 전체 계좌 수익률 아님.</small><a id="csv" hidden>전체 CSV 받기</a></section>
<script>
const $=x=>document.getElementById(x);let data=[],loaded=null,busy=false,starting=false;
const f=v=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(2):'—';
function table(id,heads,rows){let h=$(id);h.replaceChildren();for(let [i,r] of [heads,...rows].entries()){let tr=document.createElement('tr');for(let v of r){let c=document.createElement(i?'td':'th');c.textContent=v??'—';tr.append(c)}h.append(tr)}}
function draw(){table('summary',['진입','청산','신호','유효','보수 평균%','유리 평균%','중앙%','수익 비율%','익절','손절','분할/본절','시간','모호','손익비(PF)','최저%'],data.filter(r=>r.scope===$('scope').value&&r.resolution===$('h').value).map(r=>[r.rule,r.exit_method+' '+r.exit_label,r.signals,r.valid,f(r.mean_net),f(r.best_mean),f(r.median_net),f(r.win_pct),r.target_count,r.stop_count,r.partial_or_be_count,r.time_count,r.ambiguous,f(r.profit_factor),f(r.worst_net)]))}
$('scope').onchange=$('h').onchange=draw;
function opts(){$('mode').options[1].disabled=$('days').value==='90';if($('mode').options[1].disabled)$('mode').value='sample'}
$('days').onchange=opts;opts();
async function poll(){if(busy||starting)return;busy=true;try{let r=await fetch('/scalpreverse05/status',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);let s=await r.json();$('go').disabled=$('days').disabled=$('mode').disabled=$('precision').disabled=s.status==='running';$('phase').textContent=s.phase+' '+s.done+'/'+s.total;$('bar').max=Math.max(1,s.total);$('bar').value=s.done;$('info').textContent=s.universe?'대상 '+s.universe+' · 오류 '+(s.error_count||0)+' · '+(s.elapsed??'—')+'초':'';$('errors').textContent=(s.error_preview||[]).map(e=>(e.market||'')+' '+e.error).join('\n');if(s.status==='done'&&loaded!==s.scan_id){let rr=await fetch('/scalpreverse05/results',{cache:'no-store'});if(!rr.ok)throw Error('결과 HTTP '+rr.status);let d=await rr.json();if(d.scan_id!==s.scan_id)return;loaded=s.scan_id;data=d.summary;draw();$('csv').href='/scalpreverse05/csv?scan_id='+encodeURIComponent(loaded);$('csv').hidden=false;$('info').textContent+=' · C1 '+d.meta.c1_signals+' · C2 '+d.meta.c2_signals}}catch(e){$('phase').textContent='연결 오류: '+e.message}finally{busy=false}}
$('go').onclick=async()=>{if(starting||busy)return;starting=true;$('go').disabled=true;try{let r=await fetch('/scalpreverse05/start?mode='+$('mode').value+'&days='+$('days').value+'&precision='+$('precision').value,{method:'POST'});if(!r.ok||!(await r.json()).started)throw Error('검색 실행 중');loaded=null;$('csv').hidden=true;$('summary').replaceChildren()}catch(e){$('phase').textContent=e.message}finally{starting=false;poll()}};poll();setInterval(poll,2000);
</script></html>"""
def handle(h,u,ctx,post=False):
    p=u.path
    if not(p=="/scalpreverse05" or p.startswith("/scalpreverse05/")):return False
    q=parse_qs(u.query)
    if post and p=="/scalpreverse05/start":
        mode=q.get("mode",["sample"])[0];days=q.get("days",["30"])[0];precision=q.get("precision",["fast"])[0]
        if precision not in ("fast","fine") or mode not in ("all","sample") or days not in ("30","90") or (days=="90" and mode=="all"):h.js({"error":"invalid options"},400)
        else:h.js({"started":start(ctx,int(days),mode,precision)})
    elif not post and p=="/scalpreverse05":h.send(HTML,"text/html; charset=utf-8")
    elif not post and p=="/scalpreverse05/status":
        with LOCK:
            d={k:v for k,v in STATE.items() if k not in ("summary","details","errors","csv_bytes","meta")};d["error_preview"]=STATE["errors"][:8]
        h.js(d)
    elif not post and p=="/scalpreverse05/results":
        with LOCK:d=dict(scan_id=STATE.get("scan_id"),summary=STATE["summary"],meta=STATE.get("meta",{}))
        h.js(d)
    elif not post and p=="/scalpreverse05/csv":
        with LOCK:
            ok=STATE["status"]=="done" and q.get("scan_id",[""])[0]==STATE.get("scan_id");b=STATE.get("csv_bytes");name=STATE.get("csv_name")
        if not ok or not b:h.js({"error":"scan again"},409)
        else:h.send(b,"text/csv; charset=utf-8",filename=name)
    else:h.js({"error":"not found"},404)
    return True
