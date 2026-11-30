"""SCALP REVERSE V0.12 LIGHT: paired causal T415 candidate audit; no orders."""
import csv,io,math,statistics,threading,time
from concurrent.futures import ThreadPoolExecutor,as_completed
from urllib.parse import parse_qs
from market_cycle03 import collect,validmap,net,med
from datetime import datetime
from scalp_reverse09 import seq,exit_sim,metrics
from bisect import bisect_left,bisect_right
import zlib
VERSION="BITHUMB SCALP REVERSE V0.12 LIGHT"
H=3600;D=86400;S=14400
LOCK=threading.Lock()
STATE=dict(status="idle",phase="대기",done=0,total=0,summary=[],details=[],errors=[])
LAGS=(0,1,3,6,12,24)
FEATURES=("ret3h","ret24h","low_change_3h","vol_ratio3h","vol_ratio6h","ma5_gap","ma5_change","rsi14","macd_hist_pct","bb_position","bb_width_pct","atr_pct","turnover24","wick_lower","btc_ret24","relative24")
GROUPS=("TARGET","STOP","TIME","AMBIGUOUS","UNKNOWN")
def patch(**kw):
    with LOCK:STATE.update(kw)
def pct(a,b):return 100*(a/b-1) if b>0 else None
def indicators(cc):
    # Finite trailing 48-hour window; EMA seeded at first close, Wilder RSI 14.
    a=cc[0];b=a;sig=0.
    for p in cc[1:]:
        a+=(p-a)*2/13;b+=(p-b)*2/27;sig+=(a-b-sig)*2/10
    ds=[y-x for x,y in zip(cc,cc[1:])]
    up=statistics.fmean(max(x,0.) for x in ds[:14]);dn=statistics.fmean(max(-x,0.) for x in ds[:14])
    for x in ds[14:]:up=(13*up+max(x,0.))/14;dn=(13*dn+max(-x,0.))/14
    return (100-100/(1+up/dn) if dn else 100. if up else 50.),100*(a-b-sig)/cc[-1]
def snapshot_at(raw,btc,t):
    z={};r=raw.get(t-H)
    if r is None:return z
    p=r[4];h4=seq(raw,t,4);h6=seq(raw,t,6);h12=seq(raw,t,12);h15=seq(raw,t,15);h20=seq(raw,t,20);h24=seq(raw,t,24);h25=seq(raw,t,25);h48=seq(raw,t,48)
    if h4:z["ret3h"]=pct(p,h4[0][4])
    if h25:z["ret24h"]=pct(p,h25[0][4])
    if h6:
        z["low_change_3h"]=pct(min(q[3] for q in h6[-3:]),min(q[3] for q in h6[:3]))
        v=sum(q[5] for q in h6[:3]);z["vol_ratio3h"]=sum(q[5] for q in h6[-3:])/v if v else None
        ma=statistics.fmean(q[4] for q in h6[-5:]);old=statistics.fmean(q[4] for q in h6[:5])
        z.update(ma5_gap=pct(p,ma),ma5_change=pct(ma,old))
    if h12:
        v=sum(q[5] for q in h12[:6]);z["vol_ratio6h"]=sum(q[5] for q in h12[-6:])/v if v else None
    if h15:z["atr_pct"]=100*statistics.fmean(max(q[2]-q[3],abs(q[2]-a[4]),abs(q[3]-a[4])) for a,q in zip(h15,h15[1:]))/p
    if h20:
        cc=[q[4] for q in h20];ma=statistics.fmean(cc);sd=statistics.pstdev(cc)
        z.update(bb_width_pct=400*sd/ma,bb_position=(p-ma+2*sd)/(4*sd) if sd else None)
    if h24:z["turnover24"]=sum(q[6] for q in h24)
    if h48:z["rsi14"],z["macd_hist_pct"]=indicators([q[4] for q in h48])
    span=r[2]-r[3];z["wick_lower"]=(min(r[1],r[4])-r[3])/span if span>0 else None
    br=btc.get(t-H);bp=btc.get(t-25*H)
    if br and bp:
        z["btc_ret24"]=pct(br[4],bp[4])
        if z.get("ret24h") is not None:z["relative24"]=z["ret24h"]-z["btc_ret24"]
    return z
def audit_market(m,start,cut,btc,ctx):
    # One deterministic rotating entry time per market per KST day, no price/volume filter.
    raw,cov=collect(m,60,cut,start-14*D,ctx,repair_limit=0)
    c=dict(record_type="coverage",market=m,**cov,scheduled=0,eligible=0,history_unknown=0,valid_outcomes=0)
    if not raw:return [],c
    oldest=min(raw);offset=zlib.crc32(m.encode())%24;rows=[]
    for day in range(start,cut,D):
        t=day+((offset+4*(day//D))%24)*H
        if t>=cut:continue
        c["scheduled"]+=1
        if oldest+H>t-14*D:c["history_unknown"]+=1;continue
        c["eligible"]+=1
        z=dict(record_type="detail",market=m,ts=t,time=ctx["iso"](t),outcome_group="UNKNOWN",outcome_status="missing")
        hour=seq(raw,t+4*H,4) if t+4*H<=cut else None
        if hour:
            p=hour[0][1];z.update(entry_price=p,outcome_status="ok")
            for fee,suf in ((.0004,""),(.0025,"_fee25")):
                z.update({k+suf:v for k,v in exit_sim(hour,p,fee).items()})
            z["peak4"]=net(max(q[2] for q in hour),p);z["low4"]=net(min(q[3] for q in hour),p)
            z["outcome_group"]="AMBIGUOUS" if z["ambiguous"] else "TARGET" if z["exit_reason"].startswith("TARGET") else "STOP" if z["exit_reason"].startswith("STOP") else "TIME"
            c["valid_outcomes"]+=1
        elif t+4*H>cut:z["outcome_status"]="censored"
        for lag in LAGS:
            values=snapshot_at(raw,btc,t-lag*H)
            for k,v in values.items():
                if v is not None and math.isfinite(v):z["h"+str(lag)+"_"+k]=round(v,6)
        rows.append(z)
    return rows,c
def probability(tv,sv):
    if not tv or not sv:return None
    s=sorted(sv)
    return sum((bisect_left(s,v)+bisect_right(s,v))*.5 for v in tv)/(len(tv)*len(s))
def summarize(rows,start,cut):
    summary=[];features=[];split=start+(cut-start)//2
    for scope in ("ALL","EARLY","LATE"):
        rs=[r for r in rows if scope=="ALL" or (r["ts"]<split)==(scope=="EARLY")]
        cohorts={g:[r for r in rs if r["outcome_group"]==g] for g in GROUPS}
        for fee,suf in ((.04,""),(.25,"_fee25")):
            summary.append(dict(record_type="summary",scope=scope,fee_per_side_pct=fee,**metrics(rs,suf)))
        for g,pool in cohorts.items():
            summary.append(dict(record_type="outcome_count",scope=scope,group=g,count=len(pool)))
        for lag in LAGS:
            for feature in FEATURES:
                k="h"+str(lag)+"_"+feature
                groups={g:[r[k] for r in pool if k in r] for g,pool in cohorts.items()}
                tv,sv=groups["TARGET"],groups["STOP"];a=probability(tv,sv)
                z=dict(record_type="feature",scope=scope,lag_hours=lag,feature=feature,target_n=len(tv),stop_n=len(sv),target_median=med(tv),stop_median=med(sv),target_gt_stop_probability=a,
                    separation=abs(a-.5) if a is not None else None)
                for g,vs in groups.items():
                    z[g.lower()+"_valid"]=len(vs);z[g.lower()+"_median"]=med(vs)
                    z[g.lower()+"_total"]=len(cohorts[g])
                features.append(z)
    return summary,features
def run(ctx,days,mode,precision):
    begin=time.monotonic()
    try:
        ref=int(datetime(2026,11,30,0,0,tzinfo=ctx["KST"]).timestamp())
        cut=ref-90*D if precision=="holdout" else ref;start=cut-days*D
        markets=sorted({r["market"] for r in ctx["api"]("market/all") if r["market"].startswith("KRW-") and r["market"][4:] not in ctx["STABLE"] and r["market"]!="KRW-BTC"})
        total=len(markets)
        if mode=="sample" and total>80:markets=[markets[i*total//80] for i in range(80)]
        if not markets:raise ValueError("시장 목록 없음")
        patch(phase="BTC 기준 수집 → 전체 가격 역추적",total=len(markets),universe=len(markets),days=days,mode=mode)
        btc,bc=collect("KRW-BTC",60,cut,start-14*D,ctx,repair_limit=0)
        rows=[];coverage=[dict(record_type="coverage",market="KRW-BTC",**bc)];errors=[]
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs={pool.submit(audit_market,m,start,cut,btc,ctx):m for m in markets}
            for f in as_completed(jobs):
                m=jobs[f]
                try:rr,cc=f.result();rows.extend(rr);coverage.append(cc)
                except Exception as e:errors.append(dict(record_type="error",market=m,error=repr(e)))
                with LOCK:STATE["done"]+=1;STATE["error_count"]=len(errors)
        patch(phase="시점별 익절/손절 공통점 집계")
        rows.sort(key=lambda r:(r["ts"],r["market"]));summary,features=summarize(rows,start,cut)
        meta=dict(record_type="settings",version=VERSION,days=days,mode=mode,period=precision,universe=len(markets),total_universe=total,start=ctx["iso"](start),end=ctx["iso"](cut),
            raw_signals=len(rows),selected_signals=sum(r["outcome_group"]=="TARGET" for r in rows),elapsed_seconds=round(time.monotonic()-begin,1),
            notes="No C2, bearish, wick, volume or breakout entry filters. One fixed deterministic rotating KST-hour sample per market per day; CRC32 market offset +4 hours/day modulo 24; consecutive samples >=4h apart. Current listings excluding stables/BTC; require 14d observed prior hourly history, not proof of listing age. Every eligible sampled entry retained including missing/censored outcomes; four complete future hourly candles needed. Entry at scheduled 1h open, net +2/-0.7 within 4h, gap at open proxy, same candle ambiguous separated. Fee 0.04/0.25 per side summary; features by 0.04% group. Snapshots at entry boundary and 1/3/6/12/24h prior use only previously closed hourly candles, not actual rise onset. RSI and MACD trailing 48h seed; BB20 two std; missing feature not zero-filled. Equal-weight event-level comparison; no portfolio, no orders, no slippage. Not exhaustive hourly entries; descriptive retrospective statistics, not validated buy criteria.")
        allrows=[meta]+summary+features+rows+coverage+errors
        fields=list(dict.fromkeys(k for r in allrows for k in r));b=io.StringIO();w=csv.DictWriter(b,fieldnames=fields);w.writeheader();w.writerows(allrows)
        name="BITHUMB_SCALP_REVERSE_V0_12_LIGHT_"+str(days)+"D_"+mode.upper()+"_"+precision.upper()+"_"+ctx["now"]().astimezone(ctx["KST"]).strftime("%Y%m%d%H%M")+".csv"
        patch(status="done",phase="완료",summary=summary+features,meta=meta,errors=errors,error_count=len(errors),csv_bytes=("\ufeff"+b.getvalue()).encode(),csv_name=name,elapsed=round(time.monotonic()-begin,1))
    except Exception as e:patch(status="error",phase="실패",errors=[dict(error=repr(e))],error_count=1)
def start(ctx,days,mode,precision):
    with LOCK:
        if STATE["status"]=="running":return False
        STATE.clear();STATE.update(status="running",phase="준비",done=0,total=0,summary=[],errors=[],error_count=0,scan_id=str(time.time_ns()))
    threading.Thread(target=run,args=(ctx,days,mode,precision),daemon=True).start();return True
HTML=r"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BITHUMB SCALP REVERSE V0.12 LIGHT</title><style>
*{box-sizing:border-box}[hidden]{display:none!important}body{max-width:900px;margin:auto;padding:14px;background:#f5f8f7;color:#172a23;font:14px/1.6 system-ui}section{background:white;border:1px solid #d7e3dd;border-radius:12px;margin:12px 0;padding:14px}h1{font-size:23px}h2{font-size:17px}small{display:block;color:#53645d}button,a,select{font:inherit;border:1px solid #a8bfb3;border-radius:8px;padding:10px;background:white;color:#176345;text-decoration:none;display:inline-block;margin:4px 0}button{background:#176345;color:white;width:100%}button:disabled{opacity:.5}progress{width:100%}pre{white-space:pre-wrap;color:#b33b39}.scroll{overflow:auto}table{border-collapse:collapse;white-space:nowrap;width:100%;font-size:12px}td,th{padding:7px;border-bottom:1px solid #ddd;text-align:right}td:first-child,th:first-child{text-align:left}</style>
<h1>BITHUMB SCALP REVERSE V0.12 LIGHT</h1><small>조건 없는 표본 역추적 · 1/3/6/12/24h 전 공통점 · 자동 주문 없음</small><a href="/live29">← 통합 LIVE</a>
<section><label>기간 <select id="days"><option value="30">30일</option><option value="90">90일</option></select></label> <label>대상 <select id="mode"><option value="sample">80종목</option><option value="all">전체 KRW 알트</option></select></label> <label>검증 구간 <select id="precision"><option value="holdout">이전 (9/1 이전)</option><option value="recent">최근 (11/30 이전)</option></select></label><button id="go">조건 없는 역추적 시작</button><p id="phase">대기</p><progress id="bar" max="1" value="0"></progress><p id="info"></p><pre id="errors"></pre><small>종목당 하루 1회, 날짜별 진입 시간 순환. 기존 검색식 조건 없음. 순익절 +2%, 순손절 -0.7%, 4h. 모든 표본 결과 및 누락 기록. 1h 봉으로만 분석, 전 종목 1h 데이터 수집 필요. 실시간 검색기 아님.</small></section>
<section><h2>익절·손절 공통점</h2><label>구간 <select id="scope"><option>ALL</option><option>EARLY</option><option>LATE</option></select></label> <label>보기 <select id="h"><option value="summary">성과</option><option value="0">진입 직전</option><option value="1">1시간 전</option><option value="3">3시간 전</option><option value="6">6시간 전</option><option value="12">12시간 전</option><option value="24">24시간 전</option></select></label> <label>편도 수수료 <select id="fee"><option value="0.04">0.04%</option><option value="0.25">0.25%</option></select></label><div class="scroll"><table id="summary"></table></div><p id="groups"></p><small>공통점은 0.04% 기준 확정 익절/손절만 비교. 동봉 모호·시간 종료·누락 별도. 확률 50%에 가까우면 차이가 작음; 50%보다 작으면 익절값이 더 낮은 경향. 현재 상장 종목, 하루 1회 표본, 실제 매매 결과 아님. CSV에 모든 표본/지표/누락 포함.</small><a id="csv" hidden>전체 CSV 받기</a></section>
<script>
const $=x=>document.getElementById(x);let data=[],loaded=null,busy=false,starting=false;
const f=v=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(2):'—';
function table(id,heads,rows){let h=$(id);h.replaceChildren();for(let [i,r] of [heads,...rows].entries()){let tr=document.createElement('tr');for(let v of r){let c=document.createElement(i?'td':'th');c.textContent=v??'—';tr.append(c)}h.append(tr)}}
function draw(){let g=$('h').value,fee=Number($('fee').value),s=$('scope').value;$('fee').disabled=g!=='summary';$('groups').textContent=data.filter(r=>r.record_type==='outcome_count'&&r.scope===s).map(r=>r.group+' '+r.count).join(' · ');if(g==='summary'){table('summary',['표본','유효','누락','평균%','승률%','익절(보수)','손절(보수)','시간','모호','PF'],data.filter(r=>r.record_type==='summary'&&r.scope===s&&r.fee_per_side_pct===fee).map(r=>[r.signals,r.valid,r.missing,f(r.mean_net),f(r.win_pct),r.target_count,r.stop_count,r.time_count,r.ambiguous,f(r.profit_factor)]))}else{table('summary',['진입 전 지표','익절 유효','손절 유효','익절 중앙값','손절 중앙값','시간 종료 중앙값','익절값>손절값 확률%'],data.filter(r=>r.record_type==='feature'&&r.scope===s&&r.lag_hours===Number(g)).sort((a,b)=>(b.separation??-1)-(a.separation??-1)).map(r=>[r.feature,r.target_n,r.stop_n,f(r.target_median),f(r.stop_median),f(r.time_median),r.target_gt_stop_probability==null?'—':f(100*r.target_gt_stop_probability)]))}}
$('scope').onchange=$('h').onchange=$('fee').onchange=draw;
function opts(){$('mode').options[1].disabled=$('days').value==='90';if($('mode').options[1].disabled)$('mode').value='sample'}
$('days').onchange=opts;opts();
async function poll(){if(busy||starting)return;busy=true;try{let r=await fetch('/scalpreverse12/status',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);let s=await r.json();$('go').disabled=$('days').disabled=$('mode').disabled=$('precision').disabled=s.status==='running';$('phase').textContent=s.phase+' '+s.done+'/'+s.total;$('bar').max=Math.max(1,s.total);$('bar').value=s.done;$('info').textContent=s.universe?'대상 '+s.universe+' · 오류 '+(s.error_count||0)+' · '+(s.elapsed??'—')+'초':'';$('errors').textContent=(s.error_preview||[]).map(e=>(e.market||'')+' '+e.error).join('\n');if(s.status==='done'&&loaded!==s.scan_id){let rr=await fetch('/scalpreverse12/results',{cache:'no-store'});if(!rr.ok)throw Error('결과 HTTP '+rr.status);let d=await rr.json();if(d.scan_id!==s.scan_id)return;loaded=s.scan_id;data=d.summary;draw();$('csv').href='/scalpreverse12/csv?scan_id='+encodeURIComponent(loaded);$('csv').hidden=false;$('info').textContent+=' · '+d.meta.start+' ~ '+d.meta.end+' · 확정 익절 '+d.meta.selected_signals}}catch(e){$('phase').textContent='연결 오류: '+e.message}finally{busy=false}}
$('go').onclick=async()=>{if(starting||busy)return;starting=true;$('go').disabled=true;try{let r=await fetch('/scalpreverse12/start?mode='+$('mode').value+'&days='+$('days').value+'&precision='+$('precision').value,{method:'POST'});if(!r.ok||!(await r.json()).started)throw Error('검색 실행 중');loaded=null;$('csv').hidden=true;$('summary').replaceChildren()}catch(e){$('phase').textContent=e.message}finally{starting=false;poll()}};poll();setInterval(poll,2000);
</script></html>"""
def handle(h,u,ctx,post=False):
    p=u.path
    if not(p=="/scalpreverse12" or p.startswith("/scalpreverse12/")):return False
    q=parse_qs(u.query)
    if post and p=="/scalpreverse12/start":
        mode=q.get("mode",["sample"])[0];days=q.get("days",["30"])[0];precision=q.get("precision",["holdout"])[0]
        if precision not in ("holdout","recent") or mode not in ("all","sample") or days not in ("30","90") or (days=="90" and mode=="all"):h.js({"error":"invalid options"},400)
        else:h.js({"started":start(ctx,int(days),mode,precision)})
    elif not post and p=="/scalpreverse12":h.send(HTML,"text/html; charset=utf-8")
    elif not post and p=="/scalpreverse12/status":
        with LOCK:
            d={k:v for k,v in STATE.items() if k not in ("summary","details","errors","csv_bytes","meta")};d["error_preview"]=STATE["errors"][:8]
        h.js(d)
    elif not post and p=="/scalpreverse12/results":
        with LOCK:d=dict(scan_id=STATE.get("scan_id"),summary=STATE["summary"],meta=STATE.get("meta",{}))
        h.js(d)
    elif not post and p=="/scalpreverse12/csv":
        with LOCK:
            ok=STATE["status"]=="done" and q.get("scan_id",[""])[0]==STATE.get("scan_id");b=STATE.get("csv_bytes");name=STATE.get("csv_name")
        if not ok or not b:h.js({"error":"scan again"},409)
        else:h.send(b,"text/csv; charset=utf-8",filename=name)
    else:h.js({"error":"not found"},404)
    return True
