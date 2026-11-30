"""SCALP REVERSE V0.11 LIGHT: paired causal T415 candidate audit; no orders."""
import csv,io,math,statistics,threading,time
from concurrent.futures import ThreadPoolExecutor,as_completed
from urllib.parse import parse_qs
from market_cycle03 import collect,validmap,net,med
from datetime import datetime
from scalp_reverse09 import seq,shape,exit_sim,metrics,market_collect
VERSION="BITHUMB SCALP REVERSE V0.11 LIGHT"
H=3600;D=86400;S=14400
LOCK=threading.Lock()
STATE=dict(status="idle",phase="대기",done=0,total=0,summary=[],details=[],errors=[])
RULES={"C2":"기존 C2","BROAD":"음봉 15/20 + 1h 고가 돌파","REJECT":"C2 탈락 돌파"}
FEATURES=("window_change_pct","pullback_pct","down_bars","wick4_max_ratio","body_pct","volume_ratio","close_loc","atr_pct","low_change_3h","low_change_3x4h","ret3h","ret6h","close_vs_ma5","ma5_change","turnover24_coin","breakout_pct","prior6h_volume_ratio")
def patch(**kw):
    with LOCK:STATE.update(kw)
def pct(a,b):return 100*(a/b-1) if b>0 else None
def audit_market(m,by,start,cut,anchor,ctx):
    cov=dict(record_type="candidate_coverage",market=m,setup_hours=0,confirm_unknown=0,raw_buy=0,hour_bars=0)
    if not by:return [],cov
    oldest=min(by);possible=[];cache={}
    for t in range(start,cut,H):
        if oldest+S>t-14*D:continue
        b=(t-H-anchor)//S*S+anchor
        if b not in cache:
            _,s=ctx["trend21setup"](by,b,S)
            rr=seq(by,b,6,S)
            if s and rr:
                w=max((shape(q)["lower"] for q in rr[-3:] if shape(q)["wick"]),default=0.)
                cache[b]=(s,w,pct(min(q[3] for q in rr[-3:]),min(q[3] for q in rr[:3])))
            else:cache[b]=None
        if cache[b] is not None:possible.append((t,cache[b]))
    cov["setup_hours"]=len(possible)
    if not possible:return [],cov
    early=possible[0][0]-25*H
    raw=validmap(ctx["candles"](m,60,cut,200,pages=math.ceil((cut-early)/H/200)),ctx)
    cov["hour_bars"]=len(raw);rows=[];next_allowed={k:0 for k in RULES}
    for t,(s,w,low4) in possible:
        rr=seq(raw,t,4)
        if not rr:cov["confirm_unknown"]+=1;continue
        bar=rr[-1];o,hi,lo,cl=bar[1:5]
        if not (cl>o and cl>rr[-2][2]):continue
        avg=statistics.fmean(q[5] for q in rr[:-1])
        vr=bar[5]/avg if avg>0 else None
        body=pct(cl,o)
        c2=w>=.7 and vr is not None and vr>=1.2 and body<=2
        flags={"C2":c2,"BROAD":True,"REJECT":not c2}
        sel={k:flags[k] and t>=next_allowed[k] for k in RULES}
        cov["raw_buy"]+=1
        if not any(sel.values()):continue
        for k,v in sel.items():
            if v:next_allowed[k]=t+D
        z=dict(record_type="detail",market=m,ts=t,time=ctx["iso"](t),window_change_pct=s["window_change_pct"],pullback_pct=s["pullback_pct"],down_bars=s["down_bars"],
            wick4_max_ratio=w,body_pct=body,volume_ratio=vr,close_loc=(cl-lo)/(hi-lo) if hi>lo else None,low_change_3x4h=low4,
            breakout_pct=pct(cl,rr[-2][2]),pass_C2=c2,fail_wick=w<.7,fail_volume=vr is None or vr<1.2,fail_body=body>2)
        z.update({"selected_"+k:v for k,v in sel.items()})
        h6=seq(raw,t,6);h7=seq(raw,t,7);h15=seq(raw,t,15);h24=seq(raw,t,24);h12=seq(raw,t,12)
        z["ret3h"]=pct(cl,rr[0][4])
        if h6:
            z["low_change_3h"]=pct(min(q[3] for q in h6[-3:]),min(q[3] for q in h6[:3]))
            ma=statistics.fmean(q[4] for q in h6[-5:]);old=statistics.fmean(q[4] for q in h6[:5])
            z.update(close_vs_ma5=pct(cl,ma),ma5_change=pct(ma,old))
        if h7:z["ret6h"]=pct(cl,h7[0][4])
        if h15:z["atr_pct"]=100*statistics.fmean(max(q[2]-p[4],p[4]-q[3],q[2]-q[3]) for p,q in zip(h15,h15[1:]))/cl
        if h24:z["turnover24_coin"]=sum(q[6] for q in h24)
        if h12:
            prior=sum(q[5] for q in h12[:6]);z["prior6h_volume_ratio"]=sum(q[5] for q in h12[-6:])/prior if prior>0 else None
        hour=seq(raw,t+4*H,4) if t+4*H<=cut else None
        if hour:
            p=hour[0][1];z.update(entry_price=p,outcome_status="ok")
            for fee,suf in ((.0004,""),(.0025,"_fee25")):
                z.update({k+suf:v for k,v in exit_sim(hour,p,fee).items()})
            z.update(peak4=net(max(q[2] for q in hour),p),low4=net(min(q[3] for q in hour),p))
            z["outcome_group"]="AMBIGUOUS" if z["ambiguous"] else "TARGET" if z["exit_reason"].startswith("TARGET") else "STOP" if z["exit_reason"].startswith("STOP") else "TIME"
        else:z["outcome_status"]="censored" if t+4*H>cut else "missing";z["outcome_group"]="UNKNOWN"
        rows.append(z)
    return rows,cov
def summarize(rows,start,cut):
    summary=[];features=[];split=start+(cut-start)//2
    for scope in ("ALL","EARLY","LATE"):
        pool=[r for r in rows if scope=="ALL" or (r["ts"]<split)==(scope=="EARLY")]
        for rule,label in RULES.items():
            rs=[r for r in pool if r["selected_"+rule]]
            for fee,suf in ((.04,""),(.25,"_fee25")):
                met=metrics(rs,suf)
                summary.append(dict(record_type="summary",scope=scope,rule=rule,label=label,fee_per_side_pct=fee,**met))
            for key in FEATURES:
                groups={g:[r[key] for r in rs if r["outcome_group"]==g and r.get(key) is not None] for g in ("TARGET","STOP","TIME","AMBIGUOUS","UNKNOWN")}
                tv,sv=groups["TARGET"],groups["STOP"]
                # Descriptive pairwise probability, not a validated cutoff.
                auc=(sum((x>y)+.5*(x==y) for x in tv for y in sv)/(len(tv)*len(sv))) if tv and sv else None
                f=dict(record_type="feature",scope=scope,rule=rule,feature=key,target_n=len(tv),stop_n=len(sv),target_median=med(tv),stop_median=med(sv),target_gt_stop_probability=auc)
                for g,vs in groups.items():
                    f[g.lower()+"_valid"]=len(vs);f[g.lower()+"_median"]=med(vs)
                features.append(f)
    return summary,features
def run(ctx,days,mode,precision):
    begin=time.monotonic()
    try:
        end=int(ctx["now"]().timestamp());p4=ctx["candles"]("KRW-BTC",240,end,8,latest=True);ph=ctx["candles"]("KRW-BTC",60,end,8,latest=True)
        if len(p4)<2 or len(ph)<2:raise ValueError("BTC 봉 경계 부족")
        anchor=p4[-1][0]%S;ha=ph[-1][0]%H
        if anchor%H!=ha:raise ValueError("시간봉 경계 불일치")
        # Frozen cut dates; no rolling overlap with the V0.9 90-day period.
        ref=int(datetime(2026,11,30,0,0,tzinfo=ctx["KST"]).timestamp())
        ref=(ref-ha)//H*H+ha
        cut=ref-90*D if precision=="holdout" else ref
        start=cut-days*D;cut4=(cut-anchor)//S*S+anchor
        markets=sorted({r["market"] for r in ctx["api"]("market/all") if r["market"].startswith("KRW-") and r["market"][4:] not in ctx["STABLE"] and r["market"]!="KRW-BTC"})
        total=len(markets)
        if mode=="sample" and total>80:markets=[markets[i*total//80] for i in range(80)]
        if not markets:raise ValueError("시장 목록 없음")
        patch(phase="4h 하락 구간 → 1h 돌파 역추적",total=len(markets),universe=len(markets),days=days,mode=mode)
        coverage=[];errors=[];rows=[]
        def work(m):
            by,c=market_collect(m,cut4,start,ctx)
            rr,cc=audit_market(m,by,start,cut,anchor,ctx)
            return rr,[dict(record_type="market_coverage",market=m,**c),cc]
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs={pool.submit(work,m):m for m in markets}
            for f in as_completed(jobs):
                m=jobs[f]
                try:rr,cc=f.result();rows.extend(rr);coverage.extend(cc)
                except Exception as e:errors.append(dict(record_type="error",market=m,error=repr(e)))
                with LOCK:STATE["done"]+=1;STATE["error_count"]=len(errors)
        patch(phase="익절/손절 공통점 집계")
        rows.sort(key=lambda r:(r["ts"],r["market"]))
        summary,features=summarize(rows,start,cut)
        meta=dict(record_type="settings",version=VERSION,days=days,mode=mode,period=precision,universe=len(markets),total_universe=total,start=ctx["iso"](start),end=ctx["iso"](cut),
            raw_signals=sum(r.get("raw_buy",0) for r in coverage),selected_signals=sum(r["selected_C2"] for r in rows),elapsed_seconds=round(time.monotonic()-begin,1),
            notes="Retrospective audit only, no new entry filters. C2 unchanged; BROAD 15/20 4h bearish plus hourly bullish close above previous high without wick/volume/body limits; REJECT same broad but fails C2. Independent 24h cooldown for each cohort; overlap possible, not additive. 1h next open entry; +2/-0.7 net, 4h max, fees separately adjusted 0.04/0.25 per side. Feature comparison uses 0.04% and excludes same-bar ambiguous and missing from TARGET/STOP; separate time, ambiguous, unknown groups. Features only completed candles. No slippage or tick rounding; current listings; holdout relative to V0.9 window only. Descriptive probabilities, no optimized cutoff; no account simulation.")
        allrows=[meta]+summary+features+rows+coverage+errors
        fields=list(dict.fromkeys(k for r in allrows for k in r));b=io.StringIO();w=csv.DictWriter(b,fieldnames=fields);w.writeheader();w.writerows(allrows)
        name="BITHUMB_SCALP_REVERSE_V0_11_LIGHT_"+str(days)+"D_"+mode.upper()+"_"+precision.upper()+"_"+ctx["now"]().astimezone(ctx["KST"]).strftime("%Y%m%d%H%M")+".csv"
        patch(status="done",phase="완료",summary=summary+features,meta=meta,errors=errors,error_count=len(errors),csv_bytes=("\ufeff"+b.getvalue()).encode(),csv_name=name,elapsed=round(time.monotonic()-begin,1))
    except Exception as e:patch(status="error",phase="실패",errors=[dict(error=repr(e))],error_count=1)
def start(ctx,days,mode,precision):
    with LOCK:
        if STATE["status"]=="running":return False
        STATE.clear();STATE.update(status="running",phase="준비",done=0,total=0,summary=[],errors=[],error_count=0,scan_id=str(time.time_ns()))
    threading.Thread(target=run,args=(ctx,days,mode,precision),daemon=True).start();return True
HTML=r"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BITHUMB SCALP REVERSE V0.11 LIGHT</title><style>
*{box-sizing:border-box}[hidden]{display:none!important}body{max-width:900px;margin:auto;padding:14px;background:#f5f8f7;color:#172a23;font:14px/1.6 system-ui}section{background:white;border:1px solid #d7e3dd;border-radius:12px;margin:12px 0;padding:14px}h1{font-size:23px}h2{font-size:17px}small{display:block;color:#53645d}button,a,select{font:inherit;border:1px solid #a8bfb3;border-radius:8px;padding:10px;background:white;color:#176345;text-decoration:none;display:inline-block;margin:4px 0}button{background:#176345;color:white;width:100%}button:disabled{opacity:.5}progress{width:100%}pre{white-space:pre-wrap;color:#b33b39}.scroll{overflow:auto}table{border-collapse:collapse;white-space:nowrap;width:100%;font-size:12px}td,th{padding:7px;border-bottom:1px solid #ddd;text-align:right}td:first-child,th:first-child{text-align:left}</style>
<h1>BITHUMB SCALP REVERSE V0.11 LIGHT</h1><small>익절·손절 공통점 역추적 · C2 탈락 반등 포함 · 자동 주문 없음</small><a href="/live29">← 통합 LIVE</a>
<section><label>기간 <select id="days"><option value="90">90일</option><option value="30">30일</option><option value="180">180일</option></select></label> <label>대상 <select id="mode"><option value="sample">80종목</option><option value="all">전체 KRW 알트</option></select></label> <label>검증 구간 <select id="precision"><option value="holdout">이전 (9/1 이전)</option><option value="recent">최근 (11/30 이전)</option></select></label><button id="go">익절·손절 역추적 시작</button><p id="phase">대기</p><progress id="bar" max="1" value="0"></progress><p id="info"></p><pre id="errors"></pre><small>기존 C2와 하락 15/20 + 1h 양봉 고가 돌파 전체, C2 탈락 돌파를 독립 24h 중복 제한으로 비교. 순익절 +2%, 순손절 -0.7%, 최대 4h. 4h 선별 후 1h 추가 수집. 공통점은 편도 0.04% 기준, 동봉 모호·시간 종료·누락 별도. 새 매수 필터 없음.</small></section>
<section><h2>익절·손절 비교</h2><label>구간 <select id="scope"><option>ALL</option><option>EARLY</option><option>LATE</option></select></label> <label>보기 <select id="h"><option value="summary">성과</option><option value="C2">C2 공통점</option><option value="BROAD">전체 돌파 공통점</option><option value="REJECT">탈락 돌파 공통점</option></select></label> <label>편도 수수료 <select id="fee"><option value="0.04">0.04%</option><option value="0.25">0.25%</option></select></label><div class="scroll"><table id="summary"></table></div><small>공통점 표는 편도 0.04%, 익절/손절 지표 중앙값 및 유효 표본. EARLY/LATE 전후 절반. 세 그룹 중복 가능. 현재 상장 종목이며 정확한 체결 검증 아님. CSV에 모든 선택 거래, 탈락 이유, 누락 포함.</small><a id="csv" hidden>전체 CSV 받기</a></section>
<script>
const $=x=>document.getElementById(x);let data=[],loaded=null,busy=false,starting=false;
const f=v=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(2):'—';
function table(id,heads,rows){let h=$(id);h.replaceChildren();for(let [i,r] of [heads,...rows].entries()){let tr=document.createElement('tr');for(let v of r){let c=document.createElement(i?'td':'th');c.textContent=v??'—';tr.append(c)}h.append(tr)}}
function draw(){let g=$('h').value,fee=Number($('fee').value),s=$('scope').value;$('fee').disabled=g!=='summary';if(g==='summary'){table('summary',['그룹','신호','유효','누락','평균%','승률%','익절(보수)','손절(보수)','시간','모호','PF'],data.filter(r=>r.record_type==='summary'&&r.scope===s&&r.fee_per_side_pct===fee).map(r=>[r.label,r.signals,r.valid,r.missing,f(r.mean_net),f(r.win_pct),r.target_count,r.stop_count,r.time_count,r.ambiguous,f(r.profit_factor)]))}else{table('summary',['진입 지표','익절 유효','손절 유효','익절 중앙값','손절 중앙값','시간 종료 중앙값','익절값>손절값 확률%'],data.filter(r=>r.record_type==='feature'&&r.scope===s&&r.rule===g).map(r=>[r.feature,r.target_n,r.stop_n,f(r.target_median),f(r.stop_median),f(r.time_median),r.target_gt_stop_probability==null?'—':f(100*r.target_gt_stop_probability)]))}}
$('scope').onchange=$('h').onchange=$('fee').onchange=draw;
function opts(){$('mode').options[1].disabled=$('days').value==='180';if($('mode').options[1].disabled)$('mode').value='sample'}
$('days').onchange=opts;opts();
async function poll(){if(busy||starting)return;busy=true;try{let r=await fetch('/scalpreverse11/status',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);let s=await r.json();$('go').disabled=$('days').disabled=$('mode').disabled=$('precision').disabled=s.status==='running';$('phase').textContent=s.phase+' '+s.done+'/'+s.total;$('bar').max=Math.max(1,s.total);$('bar').value=s.done;$('info').textContent=s.universe?'대상 '+s.universe+' · 오류 '+(s.error_count||0)+' · '+(s.elapsed??'—')+'초':'';$('errors').textContent=(s.error_preview||[]).map(e=>(e.market||'')+' '+e.error).join('\n');if(s.status==='done'&&loaded!==s.scan_id){let rr=await fetch('/scalpreverse11/results',{cache:'no-store'});if(!rr.ok)throw Error('결과 HTTP '+rr.status);let d=await rr.json();if(d.scan_id!==s.scan_id)return;loaded=s.scan_id;data=d.summary;draw();$('csv').href='/scalpreverse11/csv?scan_id='+encodeURIComponent(loaded);$('csv').hidden=false;$('info').textContent+=' · '+d.meta.start+' ~ '+d.meta.end+' · C2 '+d.meta.selected_signals}}catch(e){$('phase').textContent='연결 오류: '+e.message}finally{busy=false}}
$('go').onclick=async()=>{if(starting||busy)return;starting=true;$('go').disabled=true;try{let r=await fetch('/scalpreverse11/start?mode='+$('mode').value+'&days='+$('days').value+'&precision='+$('precision').value,{method:'POST'});if(!r.ok||!(await r.json()).started)throw Error('검색 실행 중');loaded=null;$('csv').hidden=true;$('summary').replaceChildren()}catch(e){$('phase').textContent=e.message}finally{starting=false;poll()}};poll();setInterval(poll,2000);
</script></html>"""
def handle(h,u,ctx,post=False):
    p=u.path
    if not(p=="/scalpreverse11" or p.startswith("/scalpreverse11/")):return False
    q=parse_qs(u.query)
    if post and p=="/scalpreverse11/start":
        mode=q.get("mode",["sample"])[0];days=q.get("days",["30"])[0];precision=q.get("precision",["holdout"])[0]
        if precision not in ("holdout","recent") or mode not in ("all","sample") or days not in ("30","90","180") or (days=="180" and mode=="all"):h.js({"error":"invalid options"},400)
        else:h.js({"started":start(ctx,int(days),mode,precision)})
    elif not post and p=="/scalpreverse11":h.send(HTML,"text/html; charset=utf-8")
    elif not post and p=="/scalpreverse11/status":
        with LOCK:
            d={k:v for k,v in STATE.items() if k not in ("summary","details","errors","csv_bytes","meta")};d["error_preview"]=STATE["errors"][:8]
        h.js(d)
    elif not post and p=="/scalpreverse11/results":
        with LOCK:d=dict(scan_id=STATE.get("scan_id"),summary=STATE["summary"],meta=STATE.get("meta",{}))
        h.js(d)
    elif not post and p=="/scalpreverse11/csv":
        with LOCK:
            ok=STATE["status"]=="done" and q.get("scan_id",[""])[0]==STATE.get("scan_id");b=STATE.get("csv_bytes");name=STATE.get("csv_name")
        if not ok or not b:h.js({"error":"scan again"},409)
        else:h.send(b,"text/csv; charset=utf-8",filename=name)
    else:h.js({"error":"not found"},404)
    return True
