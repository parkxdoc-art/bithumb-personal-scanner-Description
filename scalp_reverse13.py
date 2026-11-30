"""SCALP REVERSE V0.13 LIGHT: paired causal T415 candidate audit; no orders."""
import csv,io,math,statistics,threading,time
from concurrent.futures import ThreadPoolExecutor,as_completed
from urllib.parse import parse_qs
from market_cycle03 import collect,validmap,net,med
from datetime import datetime
from scalp_reverse09 import seq,exit_sim,metrics
from scalp_reverse12 import snapshot_at as base_snapshot
from bisect import bisect_left,bisect_right
import zlib
VERSION="BITHUMB SCALP REVERSE V0.13 LIGHT"
H=3600;D=86400;S=14400
LOCK=threading.Lock()
STATE=dict(status="idle",phase="대기",done=0,total=0,summary=[],details=[],errors=[])
LAGS=(24,12,6,3,1,0)
FEATURES=("ret3h","ret24h","low_change_3h","high_change_3h","vol_ratio3h","vol_ratio6h","ma5_gap","ma5_change","ma5_ma20_gap","rsi14","macd_hist_pct","bb_position","bb_width_pct","atr_pct","turnover24","wick_lower","btc_ret24","relative24")
DELTA_FEATURES=("low_change_3h","high_change_3h","ret3h","vol_ratio3h","vol_ratio6h","ma5_gap","ma5_change","ma5_ma20_gap","rsi14","macd_hist_pct","bb_position","bb_width_pct","atr_pct","relative24")
PATTERNS=("bb_contract_expand","volume_dry_expand","ma_converge_up","rsi_recover","macd_recover","higher_low_high")
def patch(**kw):
    with LOCK:STATE.update(kw)
def pct(a,b):return 100*(a/b-1) if b>0 else None
def atr(raw,t):
    rr=seq(raw,t,15)
    if not rr:return None
    return 100*statistics.fmean(max(q[2]-q[3],abs(q[2]-p[4]),abs(q[3]-p[4])) for p,q in zip(rr,rr[1:]))/rr[-1][4]
def snapshot_at(raw,btc,t):
    z=base_snapshot(raw,btc,t)
    rr=seq(raw,t,6);r20=seq(raw,t,20)
    if rr:z["high_change_3h"]=pct(max(q[2] for q in rr[-3:]),max(q[2] for q in rr[:3]))
    if r20:z["ma5_ma20_gap"]=pct(statistics.fmean(q[4] for q in r20[-5:]),statistics.fmean(q[4] for q in r20))
    return z
def enrich(z,raw,btc):
    t=z["ts"]
    for lag in LAGS:
        for k,v in snapshot_at(raw,btc,t-lag*H).items():
            if v is not None and math.isfinite(v):z["h"+str(lag)+"_"+k]=round(v,6)
    for earlier,later in zip(LAGS,LAGS[1:]):
        for k in DELTA_FEATURES:
            a=z.get("h"+str(earlier)+"_"+k);b=z.get("h"+str(later)+"_"+k)
            if a is not None and b is not None:z["d"+str(earlier)+"_"+str(later)+"_"+k]=round(b-a,6)
    def path(k,lags):
        v=[z.get("h"+str(l)+"_"+k) for l in lags]
        return v if all(x is not None for x in v) else None
    # Exploratory sign/order patterns, no fitted numerical thresholds.
    for k,label,fn in (
        ("bb_width_pct","bb_contract_expand",lambda a,b,c:a>b and c>b),
        ("vol_ratio3h","volume_dry_expand",lambda a,b,c:a>b and b<1 and c>b and c>1),
        ("ma5_ma20_gap","ma_converge_up",lambda a,b,c:a<0 and abs(b)<abs(a) and c>0),
        ("rsi14","rsi_recover",lambda a,b,c:b>a and c>b),
        ("macd_hist_pct","macd_recover",lambda a,b,c:a<0 and b>a and c>b)):
        v=path(k,(12,3,0))
        if v is not None:z["pattern_"+label]=int(fn(*v))
    lo=z.get("h0_low_change_3h");hi=z.get("h0_high_change_3h")
    if lo is not None and hi is not None:z["pattern_higher_low_high"]=int(lo>0 and hi>0)
    return z
def audit_market(m,start,cut,btc,ctx):
    raw,cov=collect(m,60,cut,start-15*D,ctx,repair_limit=0)
    c=dict(record_type="coverage",market=m,**cov,scheduled=(cut-start)//H,history_unknown=0,missing_outcome=0,censored=0,valid_outcomes=0,target_hours=0,stop_hours=0,time_hours=0,ambiguous_hours=0,rise_after_stop_hours=0,target_episodes=0,matched_pairs=0,unmatched_episodes=0,missing_atr_target=0,missing_atr_control=0,control_candidates=0)
    if not raw:return [],c
    oldest=min(raw);events=[];controls=[];next_target=0;split=start+(cut-start)//2
    for t in range(start,cut,H):
        if oldest+H>t-14*D:c["history_unknown"]+=1;continue
        if t+4*H>cut:c["censored"]+=1;continue
        hour=seq(raw,t+4*H,4)
        if not hour:c["missing_outcome"]+=1;continue
        p=hour[0][1];v=exit_sim(hour,p,.0004)
        peak=net(max(q[2] for q in hour),p)
        group="AMBIGUOUS" if v["ambiguous"] else "TARGET" if v["exit_reason"].startswith("TARGET") else "STOP" if v["exit_reason"].startswith("STOP") else "TIME"
        c["valid_outcomes"]+=1;c[group.lower()+"_hours"]+=1
        if group=="STOP" and peak>=2:c["rise_after_stop_hours"]+=1
        # Earliest successful hourly anchor per rolling 24h episode; not the exact local bottom.
        is_event=group=="TARGET" and t>=next_target
        is_control=group=="STOP" and peak<2
        if not (is_event or is_control):continue
        if is_event:next_target=t+D;c["target_episodes"]+=1
        av=atr(raw,t)
        z=dict(record_type="detail",market=m,ts=t,time=ctx["iso"](t),entry_price=p,peak4=peak,low4=net(min(q[3] for q in hour),p),outcome_group=group,atr_match=av,**v)
        if is_event:
            events.append(z)
            if av is None or av<=0:c["missing_atr_target"]+=1
        elif av is not None and av>0:controls.append(z);c["control_candidates"]+=1
        else:c["missing_atr_control"]+=1
    # Match within same market and chronological half, within 14 days, ATR ratio 0.8–1.25.
    # Avoid reused controls and overlapping outcome windows across chosen episodes/controls.
    event_ts=[r["ts"] for r in events];used=[];used_set=set();rows=[]
    for i,e in enumerate(events):
        t=e["ts"];a=e["atr_match"];e["pair_id"]=m+":"+str(t);e["matched"]=False
        best=None;score=None
        if a is not None and a>0:
            for q in controls:
                u=q["ts"]
                if u in used_set or (u<split)!=(t<split) or abs(u-t)>14*D or abs(u-t)<24*H:continue
                ratio=q["atr_match"]/a
                if not .8<=ratio<=1.25:continue
                ix=bisect_left(event_ts,u)
                if any(abs(event_ts[j]-u)<4*H for j in (ix-1,ix) if 0<=j<len(event_ts)):continue
                ix=bisect_left(used,u)
                if any(abs(used[j]-u)<24*H for j in (ix-1,ix) if 0<=j<len(used)):continue
                s=(abs(math.log(ratio)),abs(u-t),u)
                if score is None or s<score:best=q;score=s
        e["matched"]=best is not None
        if best is not None:
            u=best["ts"];used_set.add(u);used.insert(bisect_left(used,u),u)
            best.update(pair_id=e["pair_id"],matched=True,match_atr_ratio=best["atr_match"]/a,match_time_hours=(u-t)/H)
            e.update(match_atr_ratio=best["atr_match"]/a,match_time_hours=(u-t)/H)
            rows.append(enrich(best,raw,btc));c["matched_pairs"]+=1
        else:c["unmatched_episodes"]+=1
        rows.append(enrich(e,raw,btc))
    return rows,c
def summarize(rows,start,cut):
    result=[];split=start+(cut-start)//2
    pairs={}
    for r in rows:
        if r["matched"]:pairs.setdefault(r["pair_id"],{})[r["outcome_group"]]=r
    fields=[("level",str(l),k,"h"+str(l)+"_"+k) for l in LAGS for k in FEATURES]
    fields += [("change",str(a)+"→"+str(b),k,"d"+str(a)+"_"+str(b)+"_"+k) for a,b in zip(LAGS,LAGS[1:]) for k in DELTA_FEATURES]
    fields += [("pattern","12→3→0",k,"pattern_"+k) for k in PATTERNS]
    for scope in ("ALL","EARLY","LATE"):
        ps=[(p["TARGET"],p["STOP"]) for p in pairs.values() if "TARGET" in p and "STOP" in p and (scope=="ALL" or (p["TARGET"]["ts"]<split)==(scope=="EARLY"))]
        es=[r for r in rows if r["outcome_group"]=="TARGET" and (scope=="ALL" or (r["ts"]<split)==(scope=="EARLY"))]
        result.append(dict(record_type="summary",scope=scope,target_episodes=len(es),matched_pairs=len(ps),unmatched_episodes=len(es)-len(ps),target_markets=len({r["market"] for r in es}),matched_markets=len({a["market"] for a,b in ps}),median_match_hours=med([abs(a["match_time_hours"]) for a,b in ps]),median_atr_ratio=med([a["match_atr_ratio"] for a,b in ps])))
        for kind,interval,k,field in fields:
            vs=[(a[field],b[field]) for a,b in ps if field in a and field in b]
            aa=[a for a,b in vs];bb=[b for a,b in vs];dd=[a-b for a,b in vs];n=len(vs)
            result.append(dict(record_type="feature",scope=scope,kind=kind,interval=interval,feature=k,paired_n=n,pairs_total=len(ps),target_median=med(aa),stop_median=med(bb),paired_median_delta=med(dd),target_higher_pct=100*(sum(x>0 for x in dd)+.5*sum(x==0 for x in dd))/n if n else None,
                target_pattern_pct=100*statistics.fmean(aa) if kind=="pattern" and n else None,stop_pattern_pct=100*statistics.fmean(bb) if kind=="pattern" and n else None))
    return result
def run(ctx,days,mode,precision):
    begin=time.monotonic()
    try:
        ref=int(datetime(2026,11,30,0,0,tzinfo=ctx["KST"]).timestamp())
        cut=ref-90*D if precision=="holdout" else ref;start=cut-days*D
        markets=sorted({r["market"] for r in ctx["api"]("market/all") if r["market"].startswith("KRW-") and r["market"][4:] not in ctx["STABLE"] and r["market"]!="KRW-BTC"})
        total=len(markets)
        if mode=="sample" and total>80:markets=[markets[i*total//80] for i in range(80)]
        if not markets:raise ValueError("시장 목록 없음")
        patch(phase="BTC 수집 → 매시간 상승 구간 탐색",total=len(markets),universe=len(markets),days=days,mode=mode)
        btc,bc=collect("KRW-BTC",60,cut,start-15*D,ctx,repair_limit=0)
        rows=[];coverage=[dict(record_type="coverage",market="KRW-BTC",**bc)];errors=[]
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs={pool.submit(audit_market,m,start,cut,btc,ctx):m for m in markets}
            for f in as_completed(jobs):
                m=jobs[f]
                try:rr,cc=f.result();rows.extend(rr);coverage.append(cc)
                except Exception as e:errors.append(dict(record_type="error",market=m,error=repr(e)))
                with LOCK:STATE["done"]+=1;STATE["error_count"]=len(errors)
        patch(phase="같은 종목·변동성 매칭 및 변화 과정 집계")
        rows.sort(key=lambda r:(r["ts"],r["market"]));summary=summarize(rows,start,cut)
        meta=dict(record_type="settings",version=VERSION,days=days,mode=mode,period=precision,universe=len(markets),total_universe=total,start=ctx["iso"](start),end=ctx["iso"](cut),
            raw_signals=sum(r.get("valid_outcomes",0) for r in coverage),selected_signals=sum(r["outcome_group"]=="TARGET" for r in rows),elapsed_seconds=round(time.monotonic()-begin,1),
            notes="Outcome-first retrospective case-control study, not a trading backtest. Every hourly anchor screened, 14d observed history, complete next four hourly bars, next open entry proxy, net TP 2%, SL -0.7%, fee 0.04% each side. Earliest unambiguous TARGET per rolling 24h; retrospective anchor not actual price bottom or actionable signal. STOP controls must never reach +2% within four hours; ambiguous and time groups excluded, counted in coverage. Match same market and chronological half, within 14 days and at least 24h apart from paired target; prior ATR ratio 0.8-1.25, prioritize smallest log ATR difference then time, no reused controls, controls at least 24h apart and 4h apart from all target anchors. Only matched cases enter paired feature comparisons, unmatched events retained. Level snapshots 24/12/6/3/1/0 hours before anchor using closed candles, adjacent changes and six exploratory sequence patterns. Pattern higher_low_high uses lag0 only. Matched samples intentionally enriched for winners, cannot estimate win rate/profitability. Current listed universe, no slippage, missing candles not invented, no orders. Compare both halves and different periods before designing causal strategy.")
        allrows=[meta]+summary+rows+coverage+errors
        fields=list(dict.fromkeys(k for r in allrows for k in r));b=io.StringIO();w=csv.DictWriter(b,fieldnames=fields);w.writeheader();w.writerows(allrows)
        name="BITHUMB_SCALP_REVERSE_V0_13_LIGHT_"+str(days)+"D_"+mode.upper()+"_"+precision.upper()+"_"+ctx["now"]().astimezone(ctx["KST"]).strftime("%Y%m%d%H%M")+".csv"
        patch(status="done",phase="완료",summary=summary,meta=meta,errors=errors,error_count=len(errors),csv_bytes=("\ufeff"+b.getvalue()).encode(),csv_name=name,elapsed=round(time.monotonic()-begin,1))
    except Exception as e:patch(status="error",phase="실패",errors=[dict(error=repr(e))],error_count=1)
def start(ctx,days,mode,precision):
    with LOCK:
        if STATE["status"]=="running":return False
        STATE.clear();STATE.update(status="running",phase="준비",done=0,total=0,summary=[],errors=[],error_count=0,scan_id=str(time.time_ns()))
    threading.Thread(target=run,args=(ctx,days,mode,precision),daemon=True).start();return True
HTML=r"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BITHUMB SCALP REVERSE V0.13 LIGHT</title><style>
*{box-sizing:border-box}[hidden]{display:none!important}body{max-width:900px;margin:auto;padding:14px;background:#f5f8f7;color:#172a23;font:14px/1.6 system-ui}section{background:white;border:1px solid #d7e3dd;border-radius:12px;margin:12px 0;padding:14px}h1{font-size:23px}h2{font-size:17px}small{display:block;color:#53645d}button,a,select{font:inherit;border:1px solid #a8bfb3;border-radius:8px;padding:10px;background:white;color:#176345;text-decoration:none;display:inline-block;margin:4px 0}button{background:#176345;color:white;width:100%}button:disabled{opacity:.5}progress{width:100%}pre{white-space:pre-wrap;color:#b33b39}.scroll{overflow:auto}table{border-collapse:collapse;white-space:nowrap;width:100%;font-size:12px}td,th{padding:7px;border-bottom:1px solid #ddd;text-align:right}td:first-child,th:first-child{text-align:left}</style>
<h1>BITHUMB SCALP REVERSE V0.13 LIGHT</h1><small>상승 구간 중심 역추적 · 같은 종목/변동성 비교 · 자동 주문 없음</small><a href="/live29">← 통합 LIVE</a>
<section><label>기간 <select id="days"><option value="15">15일</option><option value="30" selected>30일</option><option value="90">90일</option></select></label> <label>대상 <select id="mode"><option value="sample">80종목</option><option value="all">전체 KRW 알트</option></select></label> <label>검증 구간 <select id="precision"><option value="holdout">이전 (9/1 이전)</option><option value="recent">최근 (11/30 이전)</option></select></label><button id="go">상승 구간 역추적 시작</button><p id="phase">대기</p><progress id="bar" max="1" value="0"></progress><p id="info"></p><pre id="errors"></pre><small>매시간 4h 결과 확인, 확정 +2% 익절 시점은 24h 간격으로 추출. 같은 종목·같은 기간 절반·ATR 0.8~1.25배·14일 이내의 손절/미상승 사례와 1:1 비교. 왕복 0.08%, 손절 -0.7%. 실제 상승 시작점이 아닌 결과 기준 시간봉 앵커.</small></section>
<section><h2>성공·실패 변화 과정</h2><label>구간 <select id="scope"><option>ALL</option><option>EARLY</option><option>LATE</option></select></label> <label>보기 <select id="h"><option value="summary">표본 현황</option><option value="pattern">변화 패턴</option><option value="change">시점 사이 변화량</option><option value="level">시점별 지표</option></select></label><select id="fee" hidden><option>0.04</option></select><div class="scroll"><table id="summary"></table></div><p id="groups"></p><small>짝지어진 유효 사례만 비교. 패턴 비율은 각 그룹에서 관측된 비율이며 매매 승률이 아님. 변화량은 뒤 시점 값 - 앞 시점 값. 익절값이 더 큰 비율(동률 0.5)은 50% 근처일수록 차이가 작음. 실제 매수 조건 확정 없음. 미매칭, 누락, 동봉 모호, 전체 시간봉 결과 건수는 CSV에서 확인.</small><a id="csv" hidden>전체 CSV 받기</a></section>
<script>
const $=x=>document.getElementById(x);let data=[],loaded=null,busy=false,starting=false;
const f=v=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(2):'—';
function table(id,heads,rows){let h=$(id);h.replaceChildren();for(let [i,r] of [heads,...rows].entries()){let tr=document.createElement('tr');for(let v of r){let c=document.createElement(i?'td':'th');c.textContent=v??'—';tr.append(c)}h.append(tr)}}
function draw(){let g=$('h').value,s=$('scope').value;let a=data.find(r=>r.record_type==='summary'&&r.scope===s);$('groups').textContent=a?'상승 '+a.target_episodes+' · 매칭 '+a.matched_pairs+' · 미매칭 '+a.unmatched_episodes:'';if(g==='summary'){table('summary',['상승 에피소드','매칭','미매칭','상승 종목','매칭 종목','시간차 중앙(h)','ATR 비율 중앙'],a?[[a.target_episodes,a.matched_pairs,a.unmatched_episodes,a.target_markets,a.matched_markets,f(a.median_match_hours),f(a.median_atr_ratio)]]:[])}else{let rs=data.filter(r=>r.record_type==='feature'&&r.scope===s&&r.kind===g);if(g==='pattern'){table('summary',['패턴','유효 쌍','익절 비율%','실패 비율%'],rs.map(r=>[r.feature,r.paired_n,f(r.target_pattern_pct),f(r.stop_pattern_pct)]))}else{table('summary',['시점(h)','지표','유효 쌍','익절 중앙','실패 중앙','짝 차이 중앙','익절값 우위%'],rs.map(r=>[r.interval,r.feature,r.paired_n,f(r.target_median),f(r.stop_median),f(r.paired_median_delta),f(r.target_higher_pct)]))}}}
$('scope').onchange=$('h').onchange=draw;
function opts(){$('mode').options[1].disabled=$('days').value==='90';if($('mode').options[1].disabled)$('mode').value='sample'}
$('days').onchange=opts;opts();
async function poll(){if(busy||starting)return;busy=true;try{let r=await fetch('/scalpreverse13/status',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);let s=await r.json();$('go').disabled=$('days').disabled=$('mode').disabled=$('precision').disabled=s.status==='running';$('phase').textContent=s.phase+' '+s.done+'/'+s.total;$('bar').max=Math.max(1,s.total);$('bar').value=s.done;$('info').textContent=s.universe?'대상 '+s.universe+' · 오류 '+(s.error_count||0)+' · '+(s.elapsed??'—')+'초':'';$('errors').textContent=(s.error_preview||[]).map(e=>(e.market||'')+' '+e.error).join('\n');if(s.status==='done'&&loaded!==s.scan_id){let rr=await fetch('/scalpreverse13/results',{cache:'no-store'});if(!rr.ok)throw Error('결과 HTTP '+rr.status);let d=await rr.json();if(d.scan_id!==s.scan_id)return;loaded=s.scan_id;data=d.summary;draw();$('csv').href='/scalpreverse13/csv?scan_id='+encodeURIComponent(loaded);$('csv').hidden=false;$('info').textContent+=' · '+d.meta.start+' ~ '+d.meta.end+' · 상승 에피소드 '+d.meta.selected_signals}}catch(e){$('phase').textContent='연결 오류: '+e.message}finally{busy=false}}
$('go').onclick=async()=>{if(starting||busy)return;starting=true;$('go').disabled=true;try{let r=await fetch('/scalpreverse13/start?mode='+$('mode').value+'&days='+$('days').value+'&precision='+$('precision').value,{method:'POST'});if(!r.ok||!(await r.json()).started)throw Error('검색 실행 중');loaded=null;$('csv').hidden=true;$('summary').replaceChildren()}catch(e){$('phase').textContent=e.message}finally{starting=false;poll()}};poll();setInterval(poll,2000);
</script></html>"""
def handle(h,u,ctx,post=False):
    p=u.path
    if not(p=="/scalpreverse13" or p.startswith("/scalpreverse13/")):return False
    q=parse_qs(u.query)
    if post and p=="/scalpreverse13/start":
        mode=q.get("mode",["sample"])[0];days=q.get("days",["30"])[0];precision=q.get("precision",["holdout"])[0]
        if precision not in ("holdout","recent") or mode not in ("all","sample") or days not in ("15","30","90") or (days=="90" and mode=="all"):h.js({"error":"invalid options"},400)
        else:h.js({"started":start(ctx,int(days),mode,precision)})
    elif not post and p=="/scalpreverse13":h.send(HTML,"text/html; charset=utf-8")
    elif not post and p=="/scalpreverse13/status":
        with LOCK:
            d={k:v for k,v in STATE.items() if k not in ("summary","details","errors","csv_bytes","meta")};d["error_preview"]=STATE["errors"][:8]
        h.js(d)
    elif not post and p=="/scalpreverse13/results":
        with LOCK:d=dict(scan_id=STATE.get("scan_id"),summary=STATE["summary"],meta=STATE.get("meta",{}))
        h.js(d)
    elif not post and p=="/scalpreverse13/csv":
        with LOCK:
            ok=STATE["status"]=="done" and q.get("scan_id",[""])[0]==STATE.get("scan_id");b=STATE.get("csv_bytes");name=STATE.get("csv_name")
        if not ok or not b:h.js({"error":"scan again"},409)
        else:h.send(b,"text/csv; charset=utf-8",filename=name)
    else:h.js({"error":"not found"},404)
    return True
