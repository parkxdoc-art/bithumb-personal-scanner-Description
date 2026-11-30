"""SCALP REVERSE V0.9 LIGHT: paired causal T415 candidate audit; no orders."""
import csv,io,math,statistics,threading,time
from concurrent.futures import ThreadPoolExecutor,as_completed
from urllib.parse import parse_qs
from market_cycle03 import collect,validmap,net,med,snapshot,view
VERSION="BITHUMB SCALP REVERSE V0.9 LIGHT"
H=3600;D=86400;S=14400
LOCK=threading.Lock()
STATE=dict(status="idle",phase="대기",done=0,total=0,summary=[],details=[],errors=[])
RULES={"A":"시장 제한 없음","B":"BTC 4h -0.3% 이상","C":"4h 상승 종목 50% 이상","D":"시장 24h 거래대금 증가","E":"BTC 하락 중 독립 강세","F":"B 또는 E"}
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
def market_collect(m,cut4,start,ctx):
    return collect(m,240,cut4,start-16*D-S,ctx,repair_limit=0)
def signal_rows(m,by,start,cut,anchor,ctx):
    c=dict(record_type="candidate_coverage",market=m,setup_hours=0,confirm_unknown=0,hour_bars=0,raw_buy=0)
    if not by:return [],c
    oldest=min(by);possible=[];cache={}
    for t in range(start,cut,H):
        if oldest+S>t-14*D:continue
        b=(t-H-anchor)//S*S+anchor
        if b not in cache:cache[b]=setup_cached(by,b,ctx)
        s=cache[b]
        if s is not None and s[1] is not None and s[1]>=.7:possible.append((t,b,s))
    c["setup_hours"]=len(possible)
    if not possible:return [],c
    early=possible[0][0]-40*H
    raw=validmap(ctx["candles"](m,60,cut,200,pages=math.ceil((cut-early)/H/200)),ctx)
    c["hour_bars"]=len(raw);rows=[]
    for t,b,(s,w) in possible:
        yes=first_confirm(raw,t)
        if yes is None:c["confirm_unknown"]+=1;continue
        if not yes:continue
        bar=raw[t-H];o,hi,lo,cl=bar[1:5];body=pct(cl,o)
        if body>2:continue
        c["raw_buy"]+=1
        prev=seq(raw,t-H,3);hr=seq(raw,t,15);r36=seq(raw,t,36);r24=seq(raw,t,24);r6=seq(raw,t,6)
        z=dict(record_type="detail",market=m,ts=t,time=ctx["iso"](t),market_ts=(t-anchor)//S*S+anchor,
            wick4_max_ratio=w,body_pct=body,down_bars=s["down_bars"],window_change_pct=s["window_change_pct"],
            pullback_pct=s["pullback_pct"],volume_ratio=bar[5]/statistics.fmean(r[5] for r in prev),
            close_loc=(cl-lo)/(hi-lo) if hi>lo else None,body_ratio=(cl-o)/(hi-lo) if hi>lo else None,
            turnover24_coin=sum(r[6] for r in r24) if r24 else None)
        if hr:z["atr_pct"]=100*statistics.fmean(max(q[2]-q[3],abs(q[2]-p[4]),abs(q[3]-p[4])) for p,q in zip(hr,hr[1:]))/cl
        if r6:
            cc=[r[4] for r in r6];z.update(ma5_distance=pct(cl,statistics.fmean(cc[-5:])),ma5_rising=statistics.fmean(cc[-5:])>statistics.fmean(cc[:5]))
        if r36:
            cc=[r[4] for r in r36];rs=ctx["rsi"](cc);old=ctx["rsi"](cc[:-1]);_,mh=ctx["macd"](cc);_,mh0=ctx["macd"](cc[:-1])
            z.update(rsi14=rs,rsi_delta=rs-old if rs is not None and old is not None else None,macd_hist_pct=100*mh/cl if mh is not None else None,macd_rising=mh>mh0 if mh is not None and mh0 is not None else None)
        # Compare on the exact same closed 4h market interval as BTC.
        mt=z["market_ts"];v=view(by,mt,S)
        z["coin_ret4"]=v[0] if v is not None else None
        hour=seq(raw,t+4*H,4) if t+4*H<=cut else None
        if hour:
            p=hour[0][1];z.update(entry_price=p,outcome_status="ok")
            for fee,suf in ((.0004,""),(.0025,"_fee25")):
                v=exit_sim(hour,p,fee)
                z.update({k+suf:q for k,q in v.items()})
            z.update(peak4=net(max(r[2] for r in hour),p),low4=net(min(r[3] for r in hour),p))
        else:z["outcome_status"]="censored" if t+4*H>cut else "missing"
        rows.append(z)
    return rows,c
def exit_sim(rr,p,fee):
    def ret(q):return 100*(q*(1-fee)/(p*(1+fee))-1)
    v=best=ret(rr[-1][4]);reason="TIME";minute=240
    for i,r in enumerate(rr):
        op,hi,lo=[ret(q) for q in r[1:4]]
        if op<=-.7:v=best=op;reason="STOP_GAP";minute=i*60;break
        if op>=2:v=best=op;reason="TARGET_GAP";minute=i*60;break
        hit=hi>=2;loss=lo<=-.7
        if hit or loss:
            minute=(i+1)*60
            if loss:v=-.7;best=2. if hit else -.7;reason="STOP"
            else:v=best=2.;reason="TARGET"
            break
    return dict(exit_net=v,exit_best=best,exit_reason=reason,exit_min=minute,ambiguous=not math.isclose(v,best,abs_tol=1e-9))
def classify(z,m):
    z.update({k:m.get(k) for k in ("usable","eligible","coverage_pct","btc_ret_bar","btc_ret24","up_bar_pct","above_ma5_pct","turnover24_change_pct","turnover48_valid","median_alt_ret24")})
    z["market_valid"]=m.get("valid")
    z["market_age_hours"]=(z["ts"]-z["market_ts"])/H
    btc=m.get("btc_ret_bar");coin=z.get("coin_ret4");usable=m.get("usable",False)
    z["relative4"]=coin-btc if coin is not None and btc is not None else None
    # BTC-only condition does not require broad market completeness; breadth and value do.
    B=btc>=-.3 if btc is not None else None
    C=m["up_bar_pct"]>=50 if usable and m.get("up_bar_pct") is not None else None
    D=m["turnover24_change_pct"]>0 if usable and m.get("turnover24_change_pct") is not None and m.get("turnover48_valid",0)>=math.ceil(.8*m["eligible"]) else None
    E=(btc<0 and coin>0 and coin>btc) if btc is not None and coin is not None else None
    F=True if B is True or E is True else None if B is None or E is None else False
    for k,v in zip(RULES,(True,B,C,D,E,F)):z["pass_"+k]=v
def choose(rows):
    # Paired analysis uses first baseline episode; independent filters have their own 24h cooldown.
    cooldown={}
    for z in rows:
        for k in RULES:
            key=(z["market"],k);ok=z["pass_"+k] is True and z["ts"]>=cooldown.get(key,0)
            z["selected_"+k]=ok
            if ok:cooldown[key]=z["ts"]+D
def metrics(rs,suf=""):
    ok=[r for r in rs if "exit_net"+suf in r];v=[r["exit_net"+suf] for r in ok]
    w=[a for a in v if a>0];l=[a for a in v if a<0]
    return dict(signals=len(rs),valid=len(ok),missing=len(rs)-len(ok),mean_net=statistics.fmean(v) if v else None,
        median_net=med(v),best_mean=statistics.fmean(r["exit_best"+suf] for r in ok) if ok else None,
        win_pct=100*len(w)/len(v) if v else None,profit_factor=sum(w)/-sum(l) if l else None,
        target_count=sum(r["exit_reason"+suf].startswith("TARGET") for r in ok),
        stop_count=sum(r["exit_reason"+suf].startswith("STOP") for r in ok),
        time_count=sum(r["exit_reason"+suf]=="TIME" for r in ok),
        ambiguous=sum(r["ambiguous"+suf] for r in ok),
        worst_net=min(v,default=None),trim_top2_mean=statistics.fmean(sorted(v)[:-2]) if len(v)>2 else None)
FEATURES=("wick4_max_ratio","body_pct","down_bars","window_change_pct","pullback_pct","volume_ratio","close_loc","body_ratio","turnover24_coin","atr_pct","ma5_distance","rsi14","rsi_delta","macd_hist_pct","btc_ret_bar","btc_ret24","up_bar_pct","above_ma5_pct","turnover24_change_pct","relative4")
def summarize(rows,start,cut):
    out=[];features=[];split=cut-30*D if cut-start>30*D else start+20*D
    for scope in ("ALL","EARLY","LATE"):
        pool=[r for r in rows if scope=="ALL" or (r["ts"]<split)==(scope=="EARLY")]
        base=[r for r in pool if r["selected_A"]]
        for k,label in RULES.items():
            for group,rs in (("INDEPENDENT",[r for r in pool if r["selected_"+k]]),("PASS",[r for r in base if r["pass_"+k] is True]),("FAIL",[r for r in base if r["pass_"+k] is False]),("UNKNOWN",[r for r in base if r["pass_"+k] is None])):
                for fee,suf in ((.04,""),(.25,"_fee25")):
                    out.append(dict(record_type="summary",scope=scope,rule=k,label=label,group=group,fee_per_side_pct=fee,base_signals=len(base),**metrics(rs,suf)))
        for group,rs in (("WIN",[r for r in base if r.get("exit_net",0)>0]),("LOSS",[r for r in base if r.get("exit_net",0)<0]),("TARGET",[r for r in base if r.get("exit_reason","").startswith("TARGET")]),("STOP",[r for r in base if r.get("exit_reason","").startswith("STOP")])):
            for k in FEATURES:
                v=[r[k] for r in rs if r.get(k) is not None]
                features.append(dict(record_type="feature",scope=scope,group=group,feature=k,signals=len(rs),valid=len(v),feature_median=med(v),feature_mean=statistics.fmean(v) if v else None))
    return out,features
def run(ctx,days,mode,precision):
    begin=time.monotonic()
    try:
        end=int(ctx["now"]().timestamp());p4=ctx["candles"]("KRW-BTC",240,end,8,latest=True);ph=ctx["candles"]("KRW-BTC",60,end,8,latest=True)
        if len(p4)<2 or len(ph)<2:raise ValueError("BTC 봉 경계 부족")
        anchor=p4[-1][0]%S;ha=ph[-1][0]%H
        if anchor%H!=ha:raise ValueError("시간봉 경계 불일치")
        cut=(end-ha)//H*H+ha;start=cut-days*D;cut4=(cut-anchor)//S*S+anchor
        btc,_=market_collect("KRW-BTC",cut4,start,ctx)
        markets=sorted({r["market"] for r in ctx["api"]("market/all") if r["market"].startswith("KRW-") and r["market"][4:] not in ctx["STABLE"] and r["market"]!="KRW-BTC"})
        total=len(markets)
        if mode=="sample" and total>80:markets=[markets[i*total//80] for i in range(80)]
        if not markets:raise ValueError("시장 목록 없음")
        patch(phase="1/2 시장 4h 수집",total=len(markets)*2,universe=len(markets),days=days,mode=mode)
        coins={};coverage=[];errors=[];rows=[]
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs={pool.submit(market_collect,m,cut4,start,ctx):m for m in markets}
            for f in as_completed(jobs):
                m=jobs[f]
                try:
                    by,c=f.result();coverage.append(dict(record_type="market_coverage",market=m,**c))
                    if by:coins[m]=by
                except Exception as e:errors.append(dict(record_type="error",market=m,phase="4h",error=repr(e)))
                with LOCK:STATE["done"]+=1;STATE["error_count"]=len(errors)
            patch(phase="2/2 C2 후보 1h 수집")
            jobs={pool.submit(signal_rows,m,coins.get(m,{}),start,cut,anchor,ctx):m for m in markets}
            for f in as_completed(jobs):
                m=jobs[f]
                try:rr,c=f.result();rows.extend(rr);coverage.append(c)
                except Exception as e:errors.append(dict(record_type="error",market=m,phase="1h",error=repr(e)))
                with LOCK:STATE["done"]+=1;STATE["error_count"]=len(errors)
        patch(phase="시장 상태와 거래 연결")
        oldest={m:min(by) for m,by in coins.items()};timeline={}
        for t in sorted({r["market_ts"] for r in rows}):
            timeline[t],_=snapshot(t,S,btc,coins,oldest,len(markets),ctx["iso"])
        rows.sort(key=lambda r:(r["ts"],r["market"]))
        for r in rows:classify(r,timeline[r["market_ts"]])
        choose(rows);summary,features=summarize(rows,start,cut)
        meta=dict(record_type="settings",version=VERSION,days=days,mode=mode,precision=precision,universe=len(markets),total_universe=total,start=ctx["iso"](start),end=ctx["iso"](cut),
            raw_signals=len(rows),selected_signals=sum(r["selected_A"] for r in rows),elapsed_seconds=round(time.monotonic()-begin,1),
            notes="C2 unchanged; net TP +2%, SL -0.7%, 4h max; 0.04% and 0.25% per side tested separately with fee-adjusted price thresholds. Same baseline episode PASS/FAIL/UNKNOWN plus independent 24h cooldown by filter. Causal latest completed 4h market snapshot at or before entry; market breadth uses chosen universe (80 sample or all); turnover >=80% eligible coverage. E BTC 4h negative and coin 4h positive; F B or E. Hourly stop-first ambiguity, no slippage or order book, no portfolio cap, current listings. EARLY/LATE chronological nonoverlapping within run, not independent of previous tuning.")
        allrows=[meta]+summary+features+rows+list(timeline.values())+coverage+errors
        fields=list(dict.fromkeys(k for r in allrows for k in r));b=io.StringIO();w=csv.DictWriter(b,fieldnames=fields);w.writeheader();w.writerows(allrows)
        name="BITHUMB_SCALP_REVERSE_V0_9_LIGHT_"+str(days)+"D_"+mode.upper()+"_"+ctx["now"]().astimezone(ctx["KST"]).strftime("%Y%m%d%H%M")+".csv"
        patch(status="done",phase="완료",summary=summary,meta=meta,errors=errors,error_count=len(errors),csv_bytes=("\ufeff"+b.getvalue()).encode(),csv_name=name,elapsed=round(time.monotonic()-begin,1))
    except Exception as e:patch(status="error",phase="실패",errors=[dict(error=repr(e))],error_count=1)
def start(ctx,days,mode,precision):
    with LOCK:
        if STATE["status"]=="running":return False
        STATE.clear();STATE.update(status="running",phase="준비",done=0,total=0,summary=[],errors=[],error_count=0,scan_id=str(time.time_ns()))
    threading.Thread(target=run,args=(ctx,days,mode,precision),daemon=True).start();return True
HTML=r"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BITHUMB SCALP REVERSE V0.9 LIGHT</title><style>
*{box-sizing:border-box}[hidden]{display:none!important}body{max-width:900px;margin:auto;padding:14px;background:#f5f8f7;color:#172a23;font:14px/1.6 system-ui}section{background:white;border:1px solid #d7e3dd;border-radius:12px;margin:12px 0;padding:14px}h1{font-size:23px}h2{font-size:17px}small{display:block;color:#53645d}button,a,select{font:inherit;border:1px solid #a8bfb3;border-radius:8px;padding:10px;background:white;color:#176345;text-decoration:none;display:inline-block;margin:4px 0}button{background:#176345;color:white;width:100%}button:disabled{opacity:.5}progress{width:100%}pre{white-space:pre-wrap;color:#b33b39}.scroll{overflow:auto}table{border-collapse:collapse;white-space:nowrap;width:100%;font-size:12px}td,th{padding:7px;border-bottom:1px solid #ddd;text-align:right}td:first-child,th:first-child{text-align:left}</style>
<h1>BITHUMB SCALP REVERSE V0.9 LIGHT</h1><small>C2 고정 · 시장 필터 · 수익/손절 공통점 역추적 · 자동 주문 없음</small><a href="/live29">← 통합 LIVE</a>
<section><label>기간 <select id="days"><option value="30">30일</option><option value="90">90일</option></select></label> <label>대상 <select id="mode"><option value="sample">80종목</option><option value="all">전체 KRW 알트</option></select></label><select id="precision" hidden><option value="fast">고속</option></select><button id="go">시장 조건 역추적 시작</button><p id="phase">대기</p><progress id="bar" max="1" value="0"></progress><p id="info"></p><pre id="errors"></pre><small>진입 C2 유지, 순익절 +2%, 순손절 -0.7%, 최대 4h. 4h 시장 데이터를 재사용하고 후보 1h만 수집. 80종목은 시장 폭도 표본 기준, 전체는 전체 기준. 거래대금은 유효 80% 이상일 때 판정. 1h 동봉 손절 우선, 유리 결과 별도. 편도 0.04%/0.25% 비교. 실제 주문 없음.</small></section>
<section><h2>시장 조건 비교</h2><label>기간 <select id="scope"><option>ALL</option><option>EARLY</option><option>LATE</option></select></label> <label>비교 <select id="h"><option>PASS</option><option>FAIL</option><option>UNKNOWN</option><option>INDEPENDENT</option></select></label> <label>편도 수수료 <select id="fee"><option value="0.04">0.04%</option><option value="0.25">0.25%</option></select></label><div class="scroll"><table id="summary"></table></div><small>PASS/FAIL/UNKNOWN은 동일 기존 C2 사례 비교. INDEPENDENT는 각 필터별 24h 중복 제한. CSV에 수익/손실/익절/손절 지표 중앙값과 모든 원시 BUY, 데이터 누락 기록. 90일 EARLY 앞 60일/LATE 뒤 30일. 기존 연구와 기간 중복, 실전 검증 아님.</small><a id="csv" hidden>전체 CSV 받기</a></section>
<script>
const $=x=>document.getElementById(x);let data=[],loaded=null,busy=false,starting=false;
const f=v=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(2):'—';
function table(id,heads,rows){let h=$(id);h.replaceChildren();for(let [i,r] of [heads,...rows].entries()){let tr=document.createElement('tr');for(let v of r){let c=document.createElement(i?'td':'th');c.textContent=v??'—';tr.append(c)}h.append(tr)}}
function draw(){table('summary',['시장 조건','신호','유효','보수 평균%','유리 평균%','중앙%','수익 비율%','익절','손절','시간','모호','PF','상위2 제외%'],data.filter(r=>r.scope===$('scope').value&&r.group===$('h').value&&r.fee_per_side_pct===Number($('fee').value)).map(r=>[r.rule+' '+r.label,r.signals,r.valid,f(r.mean_net),f(r.best_mean),f(r.median_net),f(r.win_pct),r.target_count,r.stop_count,r.time_count,r.ambiguous,f(r.profit_factor),f(r.trim_top2_mean)]))}
$('scope').onchange=$('h').onchange=$('fee').onchange=draw;
function opts(){$('mode').options[1].disabled=$('days').value==='90';if($('mode').options[1].disabled)$('mode').value='sample'}
$('days').onchange=opts;opts();
async function poll(){if(busy||starting)return;busy=true;try{let r=await fetch('/scalpreverse09/status',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);let s=await r.json();$('go').disabled=$('days').disabled=$('mode').disabled=$('precision').disabled=s.status==='running';$('phase').textContent=s.phase+' '+s.done+'/'+s.total;$('bar').max=Math.max(1,s.total);$('bar').value=s.done;$('info').textContent=s.universe?'대상 '+s.universe+' · 오류 '+(s.error_count||0)+' · '+(s.elapsed??'—')+'초':'';$('errors').textContent=(s.error_preview||[]).map(e=>(e.market||'')+' '+e.error).join('\n');if(s.status==='done'&&loaded!==s.scan_id){let rr=await fetch('/scalpreverse09/results',{cache:'no-store'});if(!rr.ok)throw Error('결과 HTTP '+rr.status);let d=await rr.json();if(d.scan_id!==s.scan_id)return;loaded=s.scan_id;data=d.summary;draw();$('csv').href='/scalpreverse09/csv?scan_id='+encodeURIComponent(loaded);$('csv').hidden=false;$('info').textContent+=' · 원시 BUY '+d.meta.raw_signals+' · C2 '+d.meta.selected_signals}}catch(e){$('phase').textContent='연결 오류: '+e.message}finally{busy=false}}
$('go').onclick=async()=>{if(starting||busy)return;starting=true;$('go').disabled=true;try{let r=await fetch('/scalpreverse09/start?mode='+$('mode').value+'&days='+$('days').value+'&precision='+$('precision').value,{method:'POST'});if(!r.ok||!(await r.json()).started)throw Error('검색 실행 중');loaded=null;$('csv').hidden=true;$('summary').replaceChildren()}catch(e){$('phase').textContent=e.message}finally{starting=false;poll()}};poll();setInterval(poll,2000);
</script></html>"""
def handle(h,u,ctx,post=False):
    p=u.path
    if not(p=="/scalpreverse09" or p.startswith("/scalpreverse09/")):return False
    q=parse_qs(u.query)
    if post and p=="/scalpreverse09/start":
        mode=q.get("mode",["sample"])[0];days=q.get("days",["30"])[0];precision=q.get("precision",["fast"])[0]
        if precision not in ("fast",) or mode not in ("all","sample") or days not in ("30","90") or (days=="90" and mode=="all"):h.js({"error":"invalid options"},400)
        else:h.js({"started":start(ctx,int(days),mode,precision)})
    elif not post and p=="/scalpreverse09":h.send(HTML,"text/html; charset=utf-8")
    elif not post and p=="/scalpreverse09/status":
        with LOCK:
            d={k:v for k,v in STATE.items() if k not in ("summary","details","errors","csv_bytes","meta")};d["error_preview"]=STATE["errors"][:8]
        h.js(d)
    elif not post and p=="/scalpreverse09/results":
        with LOCK:d=dict(scan_id=STATE.get("scan_id"),summary=STATE["summary"],meta=STATE.get("meta",{}))
        h.js(d)
    elif not post and p=="/scalpreverse09/csv":
        with LOCK:
            ok=STATE["status"]=="done" and q.get("scan_id",[""])[0]==STATE.get("scan_id");b=STATE.get("csv_bytes");name=STATE.get("csv_name")
        if not ok or not b:h.js({"error":"scan again"},409)
        else:h.send(b,"text/csv; charset=utf-8",filename=name)
    else:h.js({"error":"not found"},404)
    return True
