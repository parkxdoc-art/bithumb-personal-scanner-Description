"""SCALP REVERSE V0.14.1 LIGHT: paired causal T415 candidate audit; no orders."""
import csv,io,math,statistics,threading,time
from concurrent.futures import ThreadPoolExecutor,as_completed
from urllib.parse import parse_qs
from market_cycle03 import collect,validmap,net,med
from datetime import datetime
from scalp_reverse09 import seq,exit_sim,metrics
from scalp_reverse12 import snapshot_at as base_snapshot
from bisect import bisect_left,bisect_right
import zlib
VERSION="BITHUMB SCALP REVERSE V0.14.1 LIGHT"
H=3600;D=86400;S=14400
LOCK=threading.Lock()
STATE=dict(status="idle",phase="대기",done=0,total=0,summary=[],details=[],errors=[])
RULES={"A":("5분 첫 양봉",5,0,0),"B":("5분 SMA5/12",5,5,12),"C":("5분 SMA7/20",5,7,20),"D":("15분 SMA5/12",15,5,12),"E":("15분 SMA7/20",15,7,20)}
WAIT=4*H;HOLD=4*H;M=300
def patch(**kw):
    with LOCK:STATE.update(kw)
def cross(by,t,step,short,long):
    rr=seq(by,t,long+1,step)
    if not rr:return None
    cc=[r[4] for r in rr]
    prev=statistics.fmean(cc[-short-1:-1])-statistics.fmean(cc[:-1])
    curr=statistics.fmean(cc[-short:])-statistics.fmean(cc[-long:])
    return prev,curr
def aggregate15(by,t):
    out={}
    for k in range(t-6*H,t+8*H,900):
        rr=seq(by,k+900,3,M)
        if rr:out[k]=(k,rr[0][1],max(r[2] for r in rr),min(r[3] for r in rr),rr[-1][4],sum(r[5] for r in rr),sum(r[6] for r in rr))
    return out
def equal(a,b):
    return math.isclose(a,b,rel_tol=1e-8,abs_tol=1e-12)
def check_hour(by,raw,h):
    ref=raw.get(h)
    rs=[by[k] for k in range(h,h+H,M) if k in by]
    if ref is None:return "NO_HOURLY_REFERENCE"
    if not rs:return "NO_FINE_DATA"
    agg=(rs[0][1],max(r[2] for r in rs),min(r[3] for r in rs),rs[-1][4],sum(r[5] for r in rs),sum(r[6] for r in rs))
    return "MATCH" if all(equal(a,b) for a,b in zip(agg,ref[1:])) else "OHLCV_MISMATCH"
def audit_window(m,t,raw,ctx):
    lo=t-6*H;hi=t+8*H
    by=validmap(ctx["candles"](m,5,hi,200),ctx)
    initial=sum(k not in by for k in range(lo,hi,M))
    checks={h:check_hour(by,raw,h) for h in range(lo,hi,H)}
    retry=0;retry_error="";conflicts=0
    bad=[h for h,v in checks.items() if v in ("OHLCV_MISMATCH","NO_FINE_DATA")]
    if bad:
        retry=1
        try:
            extra=validmap(ctx["candles"](m,5,max(bad)+H,200),ctx)
            for k,r in extra.items():
                if lo<=k<hi:
                    if k in by and any(not equal(a,b) for a,b in zip(by[k][1:],r[1:])):conflicts+=1
                    else:by[k]=r
        except Exception as e:retry_error=repr(e)
        checks={h:check_hour(by,raw,h) for h in range(lo,hi,H)}
    remaining=sum(k not in by for k in range(lo,hi,M))
    missing_ref=sum(v=="NO_HOURLY_REFERENCE" for v in checks.values())
    mismatch=sum(v=="OHLCV_MISMATCH" for v in checks.values())
    empty=sum(v=="NO_FINE_DATA" for v in checks.values())
    inferred=set();filled={k:r for k,r in by.items() if lo<=k<hi}
    prevs=[k for k in by if k<lo]
    prev=by[max(prevs)][4] if prevs else raw[lo-H][4] if lo-H in raw else None
    reason="verified"
    if conflicts:reason="conflicting_requery"
    elif missing_ref or mismatch or empty:reason="unverified_hour"
    else:
        for k in range(lo,hi,M):
            if k in filled:prev=filled[k][4]
            elif prev is not None:
                filled[k]=(k,prev,prev,prev,prev,0.,0.);inferred.add(k)
            else:reason="missing_seed";break
    diag=dict(record_type="diagnostic",market=m,ts=t,time=ctx["iso"](t),initial_missing=initial,original_complete=initial==0,
        recovered_bars=initial-remaining,remaining_missing=remaining,verified_inferred_bars=len(inferred) if reason=="verified" else 0,
        missing_hour_reference=missing_ref,mismatch_hours=mismatch,empty_fine_hours=empty,requery=retry,requery_error=retry_error,conflict_bars=conflicts,
        quality=reason,failed_hours=" | ".join(ctx["iso"](h)+":"+v for h,v in checks.items() if v!="MATCH"))
    return filled,inferred,diag
def simulate(by,t,fee,inferred):
    rr=seq(by,t+HOLD,HOLD//M,M)
    if not rr or t in inferred or rr[0][5]<=0:return {}
    p=rr[0][1]
    def ret(q):return 100*(q*(1-fee)/(p*(1+fee))-1)
    for i,r in enumerate(rr):
        if r[0] in inferred or r[5]<=0:continue
        op,hi,lo=[ret(q) for q in r[1:4]]
        if op<=-.7:return dict(exit_net=op,exit_best=op,exit_reason="STOP_GAP",exit_min=i*5,ambiguous=False,entry_price=p)
        if op>=2:return dict(exit_net=op,exit_best=op,exit_reason="TARGET_GAP",exit_min=i*5,ambiguous=False,entry_price=p)
        if lo<=-.7 or hi>=2:
            loss=lo<=-.7;hit=hi>=2
            return dict(exit_net=-.7 if loss else 2.,exit_best=2. if hit else -.7,exit_reason="STOP" if loss else "TARGET",exit_min=(i+1)*5,ambiguous=loss and hit,entry_price=p)
    if rr[-1][0] in inferred or rr[-1][5]<=0:return {}
    v=ret(rr[-1][4]);return dict(exit_net=v,exit_best=v,exit_reason="TIME",exit_min=240,ambiguous=False,entry_price=p)
def audit_market(m,start,cut,btc,ctx):
    raw,cv=collect(m,60,cut,start-15*D,ctx,repair_limit=0)
    cov=dict(record_type="coverage",market=m,**cv,watch_count=0,watch_unknown=0,history_unknown=0,fine_requests=0,fine_complete=0,fine_missing=0,fine_errors=0,censored=0,original_complete=0,requery=0,recovered_bars=0,inferred_bars=0,unverified=0)
    rows=[]
    if not raw:return rows,cov
    oldest=min(raw);cool=0
    for t in range(start,cut,H):
        if oldest+H>t-14*D:cov["history_unknown"]+=1;continue
        if t<cool:continue
        # Same causal WATCH for all five rules; exploratory fixed thresholds.
        v=base_snapshot(raw,btc,t)
        keys=("bb_position","rsi14","macd_hist_pct","ret3h")
        if any(v.get(k) is None for k in keys):cov["watch_unknown"]+=1;continue
        if not (v["bb_position"]<=.25 and v["rsi14"]<=45 and v["macd_hist_pct"]<0 and v["ret3h"]<0):continue
        cool=t+D;cov["watch_count"]+=1
        base=dict(record_type="detail",market=m,ts=t,time=ctx["iso"](t),watch_price=raw[t-H][4],**{k:v[k] for k in keys})
        if t+WAIT+HOLD>cut:
            cov["censored"]+=1
            rows.extend(dict(base,rule=k,status="censored") for k in RULES);continue
        cov["fine_requests"]+=1
        try:by,inferred,diag=audit_window(m,t,raw,ctx)
        except Exception as e:
            cov["fine_errors"]+=1
            rows.extend(dict(base,rule=k,status="data_error",error=repr(e)) for k in RULES);continue
        rows.append(diag)
        cov["original_complete"]+=int(diag["original_complete"])
        cov["requery"]+=diag["requery"];cov["recovered_bars"]+=diag["recovered_bars"]
        base.update(original_complete=diag["original_complete"],quality=diag["quality"],inferred_bars=diag["verified_inferred_bars"])
        if diag["quality"]!="verified":
            cov["fine_missing"]+=1;cov["unverified"]+=1
            rows.extend(dict(base,rule=k,status="data_missing",fine_missing_bars=diag["remaining_missing"]) for k in RULES);continue
        cov["fine_complete"]+=1;cov["inferred_bars"]+=len(inferred)
        agg=aggregate15(by,t)
        for rule,(label,unit,short,long) in RULES.items():
            step=unit*60;tf=by if unit==5 else agg
            z=dict(base,rule=rule,status="no_signal")
            entry=None
            for u in range(t+step,t+WAIT+1,step):
                bar=tf[u-step]
                if rule=="A":hit=bar[4]>bar[1] and bar[5]>0
                else:
                    prev,curr=cross(tf,u,step,short,long)
                    hit=prev<=0 and curr>0 and bar[5]>0
                if hit:entry=u;break
            if entry is not None:
                z.update(entry_ts=entry,entry_time=ctx["iso"](entry),delay_min=(entry-t)//60)
                if entry in inferred or by[entry][5]<=0:
                    z["status"]="entry_unfilled";rows.append(z);continue
                z["status"]="ok";z["entry_price"]=by[entry][1]
                for fee,suf in ((.0004,""),(.0025,"_fee25")):
                    z.update({k+suf:q for k,q in simulate(by,entry,fee,inferred).items()})
                if "exit_net" not in z or "exit_net_fee25" not in z:z["status"]="exit_unverified"
                z["entry_vs_watch_pct"]=100*(z["entry_price"]/base["watch_price"]-1)
                if rule!="A":
                    z["dead_cross_60m"]=False
                    for u in range(entry+step,entry+H+1,step):
                        prev,curr=cross(tf,u,step,short,long)
                        if prev>=0 and curr<0:z["dead_cross_60m"]=True;break
            rows.append(z)
    return rows,cov
def summarize(rows,start,cut):
    out=[];split=start+(cut-start)//2
    details=[r for r in rows if r["record_type"]=="detail"]
    for scope in ("ALL","EARLY","LATE"):
        pool=[r for r in details if scope=="ALL" or (r["ts"]<split)==(scope=="EARLY")]
        diag=[r for r in rows if r["record_type"]=="diagnostic" and (scope=="ALL" or (r["ts"]<split)==(scope=="EARLY"))]
        out.append(dict(record_type="quality_summary",scope=scope,watch=len(pool)//5,original_complete=sum(r["original_complete"] for r in diag),verified=sum(r["quality"]=="verified" for r in diag),verified_inferred=sum(r["quality"]=="verified" and r["verified_inferred_bars"]>0 for r in diag),recovered_bars=sum(r["recovered_bars"] for r in diag),requery=sum(r["requery"] for r in diag),missing_hour_ref_watch=sum(r["missing_hour_reference"]>0 for r in diag),mismatch_watch=sum(r["mismatch_hours"]>0 for r in diag),unverified=sum(r["quality"]!="verified" for r in diag)))
        for cohort in ("VERIFIED","RAW_ONLY"):
            candidates=[r for r in pool if r.get("quality")=="verified" and (cohort=="VERIFIED" or r.get("inferred_bars")==0)]
            groups={}
            for r in candidates:groups.setdefault((r["market"],r["ts"]),{})[r["rule"]]=r
            for fee,suf in ((.04,""),(.25,"_fee25")):
                # Common denominator: all five methods have a known exit or a known non-entry.
                def known(r):return r["status"] in ("no_signal","entry_unfilled") or "exit_net"+suf in r
                common=[g for g in groups.values() if len(g)==5 and all(known(r) for r in g.values())]
                for rule,(label,unit,short,long) in RULES.items():
                    rr=[g[rule] for g in common]
                    entered=[r for r in rr if "exit_net"+suf in r]
                    paired=[(g[rule],g["A"]) for g in common if "exit_net"+suf in g[rule] and "exit_net"+suf in g["A"]]
                    av=[r.get("exit_net"+suf,0.) for r in rr]
                    streak=longest=0
                    for r in sorted(entered,key=lambda q:(q["entry_ts"]+q["exit_min"+suf]*60,q["market"])):
                        streak=streak+1 if r["exit_reason"+suf].startswith("STOP") else 0
                        longest=max(longest,streak)
                    out.append(dict(record_type="summary",scope=scope,cohort=cohort,rule=rule,label=label,fee_per_side_pct=fee,watch=len(pool)//5,quality_watch=len(groups),complete_watch=len(rr),unknown_watch=len(pool)//5-len(rr),no_signal=sum(r["status"]=="no_signal" for r in rr),entry_unfilled=sum(r["status"]=="entry_unfilled" for r in rr),unverified_exit_watch=len(groups)-len(rr),**metrics(entered,suf),
                        mean_per_watch=statistics.fmean(av) if av else None,paired_n=len(paired),paired_delta=statistics.fmean(r["exit_net"+suf]-a["exit_net"+suf] for r,a in paired) if paired else None,
                        missed_A_target=sum(g[rule]["status"] in ("no_signal","entry_unfilled") and g["A"].get("exit_reason"+suf,"").startswith("TARGET") for g in common),
                        median_delay=med([r["delay_min"] for r in entered]),median_entry_vs_watch=med([r["entry_vs_watch_pct"] for r in entered]),dead_cross_60m=sum(r.get("dead_cross_60m",False) for r in entered) if rule!="A" else None,max_consecutive_stops=longest))
    return out
def run(ctx,days,mode,precision):
    begin=time.monotonic()
    try:
        ref=int(datetime(2026,11,30,0,0,tzinfo=ctx["KST"]).timestamp())
        cut=ref-90*D if precision=="holdout" else ref;start=cut-days*D
        markets=sorted({r["market"] for r in ctx["api"]("market/all") if r["market"].startswith("KRW-") and r["market"][4:] not in ctx["STABLE"] and r["market"]!="KRW-BTC"})
        total=len(markets)
        if mode=="sample" and total>80:markets=[markets[i*total//80] for i in range(80)]
        if not markets:raise ValueError("시장 목록 없음")
        patch(phase="1h WATCH → 후보별 5m 수집 및 비교",total=len(markets),universe=len(markets),days=days,mode=mode)
        rows=[];coverage=[];errors=[]
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs={pool.submit(audit_market,m,start,cut,{},ctx):m for m in markets}
            for f in as_completed(jobs):
                m=jobs[f]
                try:rr,cc=f.result();rows.extend(rr);coverage.append(cc)
                except Exception as e:errors.append(dict(record_type="error",market=m,error=repr(e)))
                with LOCK:STATE["done"]+=1;STATE["error_count"]=len(errors);STATE["watch_count"]=sum(q["watch_count"] for q in coverage);STATE["fine_complete"]=sum(q["fine_complete"] for q in coverage)
        patch(phase="동일 WATCH 비교 집계")
        rows.sort(key=lambda r:(r["ts"],r["market"],r.get("rule","")) );summary=summarize(rows,start,cut)
        meta=dict(record_type="settings",version=VERSION,days=days,mode=mode,period=precision,universe=len(markets),total_universe=total,start=ctx["iso"](start),end=ctx["iso"](cut),
            raw_signals=sum(r["watch_count"] for r in coverage),selected_signals=sum(r["fine_complete"] for r in coverage),elapsed_seconds=round(time.monotonic()-begin,1),
            notes="V0.14 WATCH and five SMA timings unchanged, 4h wait/hold, net TP2 SL0.7, fees 0.04/0.25. Audit each 5m window against native 1h actual-bar OHLC, volume and turnover (relative tolerance 1e-8); at most one targeted requery; conflict, missing hourly reference or mismatch excluded. Matching aggregates support but do not prove no-trade gaps. Fill only verified holes with previous close and zero volume for indicator clock, never execute in inferred or zero-volume bars. First signal requires positive-volume closed signal candle; no entry if next 5m bar has no trades; time exit unverified if final bar has no trades. Common five-rule known-outcome cohort per fee; RAW_ONLY subset excludes inferred bars. Data-quality selection can bias results; no slippage, no tick/queue, no portfolio, no orders.")
        allrows=[meta]+summary+rows+coverage+errors
        fields=list(dict.fromkeys(k for r in allrows for k in r));buf=io.StringIO();w=csv.DictWriter(buf,fieldnames=fields);w.writeheader();w.writerows(allrows)
        name="BITHUMB_SCALP_REVERSE_V0_14_1_LIGHT_"+str(days)+"D_"+mode.upper()+"_"+precision.upper()+"_"+ctx["now"]().astimezone(ctx["KST"]).strftime("%Y%m%d%H%M")+".csv"
        patch(status="done",phase="완료",summary=summary,meta=meta,errors=errors,error_count=len(errors),csv_bytes=("\ufeff"+buf.getvalue()).encode(),csv_name=name,elapsed=round(time.monotonic()-begin,1))
    except Exception as e:patch(status="error",phase="실패",errors=[dict(error=repr(e))],error_count=1)
def start(ctx,days,mode,precision):
    with LOCK:
        if STATE["status"]=="running":return False
        STATE.clear();STATE.update(status="running",phase="준비",done=0,total=0,summary=[],errors=[],error_count=0,scan_id=str(time.time_ns()))
    threading.Thread(target=run,args=(ctx,days,mode,precision),daemon=True).start();return True
HTML=r"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BITHUMB SCALP REVERSE V0.14.1 LIGHT</title><style>
*{box-sizing:border-box}[hidden]{display:none!important}body{max-width:900px;margin:auto;padding:14px;background:#f5f8f7;color:#172a23;font:14px/1.6 system-ui}section{background:white;border:1px solid #d7e3dd;border-radius:12px;margin:12px 0;padding:14px}h1{font-size:23px}h2{font-size:17px}small{display:block;color:#53645d}button,a,select{font:inherit;border:1px solid #a8bfb3;border-radius:8px;padding:10px;background:white;color:#176345;text-decoration:none;display:inline-block;margin:4px 0}button{background:#176345;color:white;width:100%}button:disabled{opacity:.5}progress{width:100%}pre{white-space:pre-wrap;color:#b33b39}.scroll{overflow:auto}table{border-collapse:collapse;white-space:nowrap;width:100%;font-size:12px}td,th{padding:7px;border-bottom:1px solid #ddd;text-align:right}td:first-child,th:first-child{text-align:left}</style>
<h1>BITHUMB SCALP REVERSE V0.14.1 LIGHT</h1><small>WATCH 공통 · 5가지 진입 타이밍 · 자동 주문 없음</small><a href="/live29">← 통합 LIVE</a>
<section><label>기간 <select id="days"><option value="15" selected>15일</option><option value="30">30일</option><option value="90">90일</option></select></label> <label>대상 <select id="mode"><option value="sample">80종목</option><option value="all">전체 KRW 알트</option></select></label> <label>검증 구간 <select id="precision"><option value="holdout">이전 (9/1 이전)</option><option value="recent">최근 (11/30 이전)</option></select></label><button id="go">골든크로스 비교 시작</button><p id="phase">대기</p><progress id="bar" max="1" value="0"></progress><p id="info"></p><pre id="errors"></pre><small>1h WATCH: BB 위치 25% 이하, RSI 45 이하, MACD 히스토그램 음수, 3h 하락. 24h 중복 제한. 4h 이내 첫 5분 양봉 또는 5/12·7/20 SMA 신규 교차(5/15분). 진입 후 4h, 순익절 +2%, 순손절 -0.7%. 5분봉과 1시간봉 OHLCV·거래대금 대조, 불일치 시 최대 1회 재조회. 검증된 무거래 추정 봉은 지표만 계산하고 체결 금지.</small></section>
<section><h2>진입 방식 비교</h2><label>구간 <select id="scope"><option>ALL</option><option>EARLY</option><option>LATE</option></select></label><label>데이터 <select id="h"><option value="VERIFIED">검증 전체</option><option value="RAW_ONLY">원본/재조회 실봉만</option></select></label><label>편도 수수료 <select id="fee"><option value="0.04">0.04%</option><option value="0.25">0.25%</option></select></label><div class="scroll"><table id="summary"></table></div><p id="groups"></p><small>WATCH당 평균은 5개 방식 모두 결과 확인 가능한 공통 사례에서 계산, 미진입 0%. 시간 종료 체결 불명확은 제외. 짝 차이는 A와 둘 다 진입한 경우. 놓친 A 익절은 미진입 사례. 연속 손절은 청산 순서 기준, 계좌 검증 아님. 5분 동봉 손절 우선. 전체 CSV에 누락/미진입 포함.</small><a id="csv" hidden>전체 CSV 받기</a></section>
<script>
const $=x=>document.getElementById(x);let data=[],loaded=null,busy=false,starting=false;
const f=v=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(2):'—';
function table(id,heads,rows){let h=$(id);h.replaceChildren();for(let [i,r] of [heads,...rows].entries()){let tr=document.createElement('tr');for(let v of r){let c=document.createElement(i?'td':'th');c.textContent=v??'—';tr.append(c)}h.append(tr)}}
function draw(){let s=$('scope').value,fee=Number($('fee').value);let rs=data.filter(r=>r.record_type==='summary'&&r.scope===s&&r.fee_per_side_pct===fee&&r.cohort===$('h').value);let q=data.find(r=>r.record_type==='quality_summary'&&r.scope===s);$('groups').textContent=q?'WATCH '+q.watch+' · 최초 연속봉 '+q.original_complete+' · 대조 통과 '+q.verified+' · 무거래 추정 보완 '+q.verified_inferred+' · 재조회 복구 봉 '+q.recovered_bars+' · 1h 기준 누락 '+q.missing_hour_ref_watch+' · 불일치 '+q.mismatch_watch+' · 공통 비교 '+(rs[0]?.complete_watch??0):'';table('summary',['방식','진입','미신호','미체결','평균%','WATCH당%','승률%','PF','익절','손절','동봉','진입지연(분)','A 대비 짝 차이%p','짝 수','놓친 A 익절','1h 데드크로스','연속 손절'],rs.map(r=>[r.rule+' '+r.label,r.valid,r.no_signal,r.entry_unfilled,f(r.mean_net),f(r.mean_per_watch),f(r.win_pct),f(r.profit_factor),r.target_count,r.stop_count,r.ambiguous,f(r.median_delay),f(r.paired_delta),r.paired_n,r.missed_A_target,r.dead_cross_60m,r.max_consecutive_stops]))}
$('scope').onchange=$('fee').onchange=$('h').onchange=draw;
function opts(){$('mode').options[1].disabled=$('days').value==='90';if($('mode').options[1].disabled)$('mode').value='sample'}
$('days').onchange=opts;opts();
async function poll(){if(busy||starting)return;busy=true;try{let r=await fetch('/scalpreverse141/status',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);let s=await r.json();$('go').disabled=$('days').disabled=$('mode').disabled=$('precision').disabled=s.status==='running';$('phase').textContent=s.phase+' '+s.done+'/'+s.total;$('bar').max=Math.max(1,s.total);$('bar').value=s.done;$('info').textContent=s.universe?'대상 '+s.universe+' · 오류 '+(s.error_count||0)+' · '+(s.elapsed??'—')+'초':'';$('errors').textContent=(s.error_preview||[]).map(e=>(e.market||'')+' '+e.error).join('\n');if(s.status==='done'&&loaded!==s.scan_id){let rr=await fetch('/scalpreverse141/results',{cache:'no-store'});if(!rr.ok)throw Error('결과 HTTP '+rr.status);let d=await rr.json();if(d.scan_id!==s.scan_id)return;loaded=s.scan_id;data=d.summary;draw();$('csv').href='/scalpreverse141/csv?scan_id='+encodeURIComponent(loaded);$('csv').hidden=false;$('info').textContent+=' · '+d.meta.start+' ~ '+d.meta.end+' · WATCH '+d.meta.raw_signals+' · 유효 '+d.meta.selected_signals}}catch(e){$('phase').textContent='연결 오류: '+e.message}finally{busy=false}}
$('go').onclick=async()=>{if(starting||busy)return;starting=true;$('go').disabled=true;try{let r=await fetch('/scalpreverse141/start?mode='+$('mode').value+'&days='+$('days').value+'&precision='+$('precision').value,{method:'POST'});if(!r.ok||!(await r.json()).started)throw Error('검색 실행 중');loaded=null;$('csv').hidden=true;$('summary').replaceChildren()}catch(e){$('phase').textContent=e.message}finally{starting=false;poll()}};poll();setInterval(poll,2000);
</script></html>"""
def handle(h,u,ctx,post=False):
    p=u.path
    if not(p=="/scalpreverse141" or p.startswith("/scalpreverse141/")):return False
    q=parse_qs(u.query)
    if post and p=="/scalpreverse141/start":
        mode=q.get("mode",["sample"])[0];days=q.get("days",["30"])[0];precision=q.get("precision",["holdout"])[0]
        if precision not in ("holdout","recent") or mode not in ("all","sample") or days not in ("15","30","90") or (days=="90" and mode=="all"):h.js({"error":"invalid options"},400)
        else:h.js({"started":start(ctx,int(days),mode,precision)})
    elif not post and p=="/scalpreverse141":h.send(HTML,"text/html; charset=utf-8")
    elif not post and p=="/scalpreverse141/status":
        with LOCK:
            d={k:v for k,v in STATE.items() if k not in ("summary","details","errors","csv_bytes","meta")};d["error_preview"]=STATE["errors"][:8]
        h.js(d)
    elif not post and p=="/scalpreverse141/results":
        with LOCK:d=dict(scan_id=STATE.get("scan_id"),summary=STATE["summary"],meta=STATE.get("meta",{}))
        h.js(d)
    elif not post and p=="/scalpreverse141/csv":
        with LOCK:
            ok=STATE["status"]=="done" and q.get("scan_id",[""])[0]==STATE.get("scan_id");b=STATE.get("csv_bytes");name=STATE.get("csv_name")
        if not ok or not b:h.js({"error":"scan again"},409)
        else:h.send(b,"text/csv; charset=utf-8",filename=name)
    else:h.js({"error":"not found"},404)
    return True
