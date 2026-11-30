"""VOLATILITY EXPANSION V0.1 LIGHT: causal hourly breakout event study; no orders."""
import csv,io,math,statistics,threading,time
from concurrent.futures import ThreadPoolExecutor,as_completed
from urllib.parse import parse_qs
from market_cycle03 import collect,validmap,net,med
from datetime import datetime
from scalp_reverse09 import seq,exit_sim,metrics
from scalp_reverse12 import snapshot_at as base_snapshot
from bisect import bisect_left,bisect_right
import zlib
VERSION="BITHUMB VOLATILITY EXPANSION V0.1 LIGHT"
H=3600;D=86400;S=14400
LOCK=threading.Lock()
STATE=dict(status="idle",phase="대기",done=0,total=0,summary=[],details=[],errors=[])
HORIZONS=(2,4,8)
FACTORS={"A":"일반 돌파 (압축 없음)","B":"압축 후 돌파","C":"압축 돌파 + 다음 봉 확인"}
def patch(**kw):
    with LOCK:STATE.update(kw)
def pct(a,b):return 100*(a/b-1) if b>0 else None
def average(xs):return statistics.fmean(xs) if xs else None
def future(by,t,h):
    rr=seq(by,t+h*H,h)
    if not rr:return None
    return pct(rr[-1][4],rr[0][1])
def fee_return(x,f):
    return 100*((1+x/100)*(1-f)/(1+f)-1)
def width(rr):
    return (max(r[2] for r in rr)-min(r[3] for r in rr))/rr[0][1]
def analyze(coins,btc,markets,start,cut,ctx):
    coverage=[];events=[];details=[];daily={}
    for m,by in coins.items():
        if not by:continue
        oldest=min(by);last_event=-10**12
        c=dict(record_type="coverage_signal",market=m,eligible=0,past_complete=0,liquid=0,compression=0,breakouts=0,cooldown_skipped=0,A=0,B=0,C=0,confirm_missing=0,confirm_failed=0)
        for t in range(start,cut-9*H+1,H):
            if oldest+H>t-14*D:continue
            c["eligible"]+=1
            # t is the next-hour open, not the breakout bar open. 36 preceding bars plus closed breakout bar.
            rr=seq(by,t,37)
            if not rr:continue
            c["past_complete"]+=1
            if sum(r[6] for r in rr[-25:-1])<100000000:continue
            c["liquid"]+=1
            old1,old2,recent,signal=rr[:12],rr[12:24],rr[24:36],rr[36]
            base=(width(old1)+width(old2))/2
            volbase=statistics.fmean(r[5] for r in old1+old2)
            v=statistics.fmean(r[5] for r in recent)
            if base<=0 or volbase<=0 or v<=0:continue
            wr=width(recent)/base;vr=v/volbase
            compressed=wr<=.60 and vr<=.70
            if compressed:c["compression"]+=1
            upper=max(r[2] for r in recent)
            expansion=signal[5]/v
            if not (signal[4]>upper and signal[4]>signal[1] and expansion>=1.5):continue
            c["breakouts"]+=1
            if t-last_event<9*H:
                c["cooldown_skipped"]+=1
                continue
            last_event=t
            factor="B" if compressed else "A"
            c[factor]+=1
            br=seq(btc,t,7)
            regime="UNKNOWN"
            if br:
                change=pct(br[-1][4],br[0][4]);regime="UP" if change>0 else "DOWN" if change<0 else "FLAT"
            conf=by.get(t)
            confirmed=bool(conf and conf[4]>upper and conf[4]>=signal[4])
            if compressed:
                if not conf:c["confirm_missing"]+=1
                elif not confirmed:c["confirm_failed"]+=1
                else:c["C"]+=1
            d=dict(record_type="signal",market=m,ts=t,time=ctx["iso"](t),factor=factor,regime=regime,width_ratio=wr,volume_ratio=vr,breakout_volume_ratio=expansion,breakout_level=upper,breakout_close=signal[4],turnover24=sum(r[6] for r in rr[-25:-1]),confirmation="missing" if conf is None else "yes" if confirmed else "no")
            details.append(d)
            for f,entry in [(factor,t)]+([("C",t+H)] if compressed and confirmed else []):
                for h in HORIZONS:
                    path=seq(by,entry+h*H,h)
                    g=pct(path[-1][4],path[0][1]) if path else None
                    row=dict(record_type="event",market=m,ts=t,time=ctx["iso"](t),entry_ts=entry,entry_time=ctx["iso"](entry),factor=f,regime=regime,horizon=h,complete=bool(path),gross=g,width_ratio=wr,volume_ratio=vr,breakout_volume_ratio=expansion,confirmed=confirmed)
                    if path:
                        price=path[0][1]
                        row.update(entry_price=price,exit_price=path[-1][4],net08=fee_return(g,.0004),net50=fee_return(g,.0025),mae=min(0,pct(min(r[3] for r in path),price)),mfe=max(0,pct(max(r[2] for r in path),price)))
                    # Diagnostic only: same confirmed subset, same exit time, earlier entry.
                    if f=="C":
                        earlier=seq(by,entry+h*H,h+1)
                        row["paired_early_net08"]=fee_return(pct(earlier[-1][4],earlier[0][1]),.0004) if earlier else None
                    events.append(row)
        coverage.append(c)
    return coverage,events,details
def summarize(events,start,cut):
    out=[];split=start+(cut-start)//2
    for scope in ("ALL","EARLY","LATE","UP","DOWN"):
        for factor,label in FACTORS.items():
            for h in HORIZONS:
                rr=[r for r in events if r["factor"]==factor and r["horizon"]==h and (scope=="ALL" or scope=="EARLY" and r["ts"]<split or scope=="LATE" and r["ts"]>=split or scope in ("UP","DOWN") and r["regime"]==scope)]
                vv=[r for r in rr if r["complete"]]
                ns=[r["net08"] for r in vv];ns50=[r["net50"] for r in vv]
                # Remove top 5% (at least one when n>=2), sensitivity only.
                trim=max(1,math.ceil(.05*len(vv))) if len(vv)>=2 else 0
                pair=[r for r in vv if r.get("paired_early_net08") is not None]
                byday={}
                for r in vv:byday.setdefault(r["ts"]//D,[]).append(r["net08"])
                out.append(dict(record_type="summary",scope=scope,cohort="COMPLETE",factor=factor,label=label,horizon=h,signals=len(rr),valid=len(vv),missing=len(rr)-len(vv),coverage_pct=100*len(vv)/len(rr) if rr else None,
                    signal_days=len({r["ts"]//D for r in rr}),unique_markets=len({r["market"] for r in rr}),gross=average([r["gross"] for r in vv]),net08=average(ns),net50=average(ns50),median08=med(ns),median50=med(ns50),win08=100*sum(x>0 for x in ns)/len(ns) if ns else None,
                    win50=100*sum(x>0 for x in ns50)/len(ns50) if ns50 else None,trim_n=len(vv)-trim if trim else 0,trim08=average(sorted(ns)[:-trim]) if trim else None,trim50=average(sorted(ns50)[:-trim]) if trim else None,
                    daily_equal_net08=average([average(v) for v in byday.values()]),avg_mae=average([r["mae"] for r in vv]),avg_mfe=average([r["mfe"] for r in vv]),paired_n=len(pair),
                    paired_early08=average([r["paired_early_net08"] for r in pair]),paired_late08=average([r["net08"] for r in pair])))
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
        patch(phase="1시간봉 시장 데이터 수집",total=len(markets),universe=len(markets),days=days,mode=mode)
        btc,bc=collect("KRW-BTC",60,cut,start-17*D,ctx,repair_limit=2)
        coins={};coverage=[dict(record_type="coverage",market="KRW-BTC",**bc)];errors=[]
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs={pool.submit(collect,m,60,cut,start-17*D,ctx,repair_limit=2):m for m in markets}
            for f in as_completed(jobs):
                m=jobs[f]
                try:by,cv=f.result();coins[m]=by;coverage.append(dict(record_type="coverage",market=m,**cv))
                except Exception as e:errors.append(dict(record_type="error",market=m,error=repr(e)))
                with LOCK:STATE["done"]+=1;STATE["error_count"]=len(errors)
        patch(phase="변동성 압축 및 돌파 신호 검증")
        cvt,tl,details=analyze(coins,btc,markets,start,cut,ctx);summary=summarize(tl,start,cut)
        meta=dict(record_type="settings",version=VERSION,days=days,mode=mode,period=precision,universe=len(markets),total_universe=total,start=ctx["iso"](start),end=ctx["iso"](cut),raw_signals=sum(r["eligible"] for r in cvt),selected_signals=sum(r["past_complete"] for r in cvt),breakouts=sum(r["breakouts"] for r in cvt),a_signals=sum(r["A"] for r in cvt),b_signals=sum(r["B"] for r in cvt),c_signals=sum(r["C"] for r in cvt),elapsed_seconds=round(time.monotonic()-begin,1),
            notes="V0.1 fixed exploratory settings; current listed KRW alt sample80 or all, excluding BTC/stablecoins, observed history >=14d. Hourly signals. Need 37 consecutive closed bars; 24h prior turnover >=100m KRW excluding breakout bar. Recent 12h range normalized by first open divided by mean normalized range of prior two 12h blocks <=0.60, recent mean coin volume/prior24h mean <=0.70. Breakout candle bullish close above preceding12h high, volume >=1.5x recent12h mean. A noncompressed breakout; B compressed breakout; C B with next candle close above prior range and >= breakout close, entry next open. A/B cooldown 9h per coin, selected independent of future; no portfolio cap, events may overlap across coins. 2/4/8h future consecutive actual bars, no fill for missing, entry open exit close, no SL/TP, zero slippage, fee proxies 0.08/0.50. C paired earlier return same confirmed subset and same exit time is hindsight diagnostic only. BTC6 regime measured at original event. Equal event weighting and separate daily equal metric; UTC day grouping. Remove top 5% returns only for robustness, not a trading rule. Fixed reused historical periods; current listings survivorship and missing data remain. No orders")
        allrows=[meta]+summary+cvt+tl+details+coverage+errors
        fields=list(dict.fromkeys(k for r in allrows for k in r));buf=io.StringIO();w=csv.DictWriter(buf,fieldnames=fields);w.writeheader();w.writerows(allrows)
        name="BITHUMB_VOLATILITY_EXPANSION_V0_1_LIGHT_"+str(days)+"D_"+mode.upper()+"_"+precision.upper()+"_"+ctx["now"]().astimezone(ctx["KST"]).strftime("%Y%m%d%H%M")+".csv"
        patch(status="done",phase="완료",summary=summary,meta=meta,errors=errors,error_count=len(errors),csv_bytes=("\ufeff"+buf.getvalue()).encode(),csv_name=name,elapsed=round(time.monotonic()-begin,1))
    except Exception as e:patch(status="error",phase="실패",errors=[dict(error=repr(e))],error_count=1)
def start(ctx,days,mode,precision):
    with LOCK:
        if STATE["status"]=="running":return False
        STATE.clear();STATE.update(status="running",phase="준비",done=0,total=0,summary=[],errors=[],error_count=0,scan_id=str(time.time_ns()))
    threading.Thread(target=run,args=(ctx,days,mode,precision),daemon=True).start();return True
HTML=r"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BITHUMB VOLATILITY EXPANSION V0.1 LIGHT</title><style>
*{box-sizing:border-box}[hidden]{display:none!important}body{max-width:900px;margin:auto;padding:14px;background:#f5f8f7;color:#172a23;font:14px/1.6 system-ui}section{background:white;border:1px solid #d7e3dd;border-radius:12px;margin:12px 0;padding:14px}h1{font-size:23px}h2{font-size:17px}small{display:block;color:#53645d}button,a,select{font:inherit;border:1px solid #a8bfb3;border-radius:8px;padding:10px;background:white;color:#176345;text-decoration:none;display:inline-block;margin:4px 0}button{background:#176345;color:white;width:100%}button:disabled{opacity:.5}progress{width:100%}pre{white-space:pre-wrap;color:#b33b39}.scroll{overflow:auto}table{border-collapse:collapse;white-space:nowrap;width:100%;font-size:12px}td,th{padding:7px;border-bottom:1px solid #ddd;text-align:right}td:first-child,th:first-child{text-align:left}</style>
<h1>BITHUMB VOLATILITY EXPANSION V0.1 LIGHT</h1><small>1시간봉 · 변동성 압축/돌파 비교 · 자동 주문 없음</small><a href="/live29">← 통합 LIVE</a>
<section><label>기간 <select id="days"><option value="15">15일</option><option value="30" selected>30일</option><option value="90">90일</option></select></label> <label>대상 <select id="mode"><option value="sample">80종목</option><option value="all">전체 KRW 알트</option></select></label> <label>기간 구분 <select id="precision"><option value="holdout">이전 (9/1 이전)</option><option value="recent">최근 (11/30 이전)</option></select></label><button id="go">변동성 검증 시작</button><p id="phase">대기</p><progress id="bar" max="1" value="0"></progress><p id="info"></p><pre id="errors"></pre><small>최근 12h 변동폭 ≤ 이전 12h 두 구간 평균의 60%, 거래량 ≤ 이전 24h 평균의 70%. 돌파봉 종가가 최근 12h 고점 상회, 양봉, 거래량 1.5배 이상. 직전 24h 거래대금 1억원 이상. 동일 종목 9h 중복 제한.</small></section>
<section><h2>돌파 유형별 수익 비교</h2><label>구간 <select id="scope"><option>ALL</option><option>EARLY</option><option>LATE</option><option>UP</option><option>DOWN</option></select></label> <label>경과 <select id="h"><option value="2">2h</option><option value="4" selected>4h</option><option value="8">8h</option></select></label><label>데이터 <select id="fee"><option value="COMPLETE">미래 봉 완전</option></select></label><div class="scroll"><table id="summary"></table></div><p id="groups"></p><small>A 일반 돌파 / B 압축 돌파 / C 다음 봉 확인 후 진입. 평균은 개별 이벤트 동일 가중. 수수료 0.08/0.50%, 손절·익절 없음, 실제 포트폴리오 아님. 최고 5% 제외는 사후 진단. UP/DOWN은 돌파 시점 BTC 6h 방향. CSV에 모든 신호·누락·가격·최대 유리/불리 움직임 기록.</small><a id="csv" hidden>전체 CSV 받기</a></section>
<script>
const $=x=>document.getElementById(x);let data=[],loaded=null,busy=false,starting=false;
const f=v=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(2):'—';
function table(id,heads,rows){let h=$(id);h.replaceChildren();for(let [i,r] of [heads,...rows].entries()){let tr=document.createElement('tr');for(let v of r){let c=document.createElement(i?'td':'th');c.textContent=v??'—';tr.append(c)}h.append(tr)}}
function draw(){let s=$('scope').value,h=Number($('h').value),co=$('fee').value;let rs=data.filter(r=>r.scope===s&&r.horizon===h&&r.cohort===co);table('summary',['유형','유효/전체','순0.08%','순0.50%','중앙값0.08%','승률0.08%','상위5% 제외0.08%','상위5% 제외0.50%','평균 최대불리%','평균 최대유리%','신호일','종목수'],rs.map(r=>[r.label,r.valid+'/'+r.signals,f(r.net08),f(r.net50),f(r.median08),f(r.win08),f(r.trim08),f(r.trim50),f(r.avg_mae),f(r.avg_mfe),r.signal_days,r.unique_markets]));$('groups').textContent='상위5% 제외는 사후 진단. C는 확인된 사례에만 진입하므로 B와 표본이 다름. 동일 청산 시점 비교는 CSV paired 항목 참고.'}
$('scope').onchange=$('h').onchange=$('fee').onchange=draw;
function opts(){$('mode').options[1].disabled=$('days').value==='90';if($('mode').options[1].disabled)$('mode').value='sample'}
$('days').onchange=opts;opts();
async function poll(){if(busy||starting)return;busy=true;try{let r=await fetch('/volexp01/status',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);let s=await r.json();$('go').disabled=$('days').disabled=$('mode').disabled=$('precision').disabled=s.status==='running';$('phase').textContent=s.phase+' '+s.done+'/'+s.total;$('bar').max=Math.max(1,s.total);$('bar').value=s.done;$('info').textContent=s.universe?'대상 '+s.universe+' · 오류 '+(s.error_count||0)+' · '+(s.elapsed??'—')+'초':'';$('errors').textContent=(s.error_preview||[]).map(e=>(e.market||'')+' '+e.error).join('\n');if(s.status==='done'&&loaded!==s.scan_id){let rr=await fetch('/volexp01/results',{cache:'no-store'});if(!rr.ok)throw Error('결과 HTTP '+rr.status);let d=await rr.json();if(d.scan_id!==s.scan_id)return;loaded=s.scan_id;data=d.summary;draw();$('csv').href='/volexp01/csv?scan_id='+encodeURIComponent(loaded);$('csv').hidden=false;$('info').textContent+=' · '+d.meta.start+' ~ '+d.meta.end+' · 연속봉 충족 '+d.meta.selected_signals+'/'+d.meta.raw_signals+' · A/B/C '+d.meta.a_signals+'/'+d.meta.b_signals+'/'+d.meta.c_signals}}catch(e){$('phase').textContent='연결 오류: '+e.message}finally{busy=false}}
$('go').onclick=async()=>{if(starting||busy)return;starting=true;$('go').disabled=true;try{let r=await fetch('/volexp01/start?mode='+$('mode').value+'&days='+$('days').value+'&precision='+$('precision').value,{method:'POST'});if(!r.ok||!(await r.json()).started)throw Error('검색 실행 중');loaded=null;$('csv').hidden=true;$('summary').replaceChildren()}catch(e){$('phase').textContent=e.message}finally{starting=false;poll()}};poll();setInterval(poll,2000);
</script></html>"""
def handle(h,u,ctx,post=False):
    p=u.path
    if not(p=="/volexp01" or p.startswith("/volexp01/")):return False
    q=parse_qs(u.query)
    if post and p=="/volexp01/start":
        mode=q.get("mode",["sample"])[0];days=q.get("days",["30"])[0];precision=q.get("precision",["holdout"])[0]
        if precision not in ("holdout","recent") or mode not in ("all","sample") or days not in ("15","30","90") or (days=="90" and mode=="all"):h.js({"error":"invalid options"},400)
        else:h.js({"started":start(ctx,int(days),mode,precision)})
    elif not post and p=="/volexp01":h.send(HTML,"text/html; charset=utf-8")
    elif not post and p=="/volexp01/status":
        with LOCK:
            d={k:v for k,v in STATE.items() if k not in ("summary","details","errors","csv_bytes","meta")};d["error_preview"]=STATE["errors"][:8]
        h.js(d)
    elif not post and p=="/volexp01/results":
        with LOCK:d=dict(scan_id=STATE.get("scan_id"),summary=STATE["summary"],meta=STATE.get("meta",{}))
        h.js(d)
    elif not post and p=="/volexp01/csv":
        with LOCK:
            ok=STATE["status"]=="done" and q.get("scan_id",[""])[0]==STATE.get("scan_id");b=STATE.get("csv_bytes");name=STATE.get("csv_name")
        if not ok or not b:h.js({"error":"scan again"},409)
        else:h.send(b,"text/csv; charset=utf-8",filename=name)
    else:h.js({"error":"not found"},404)
    return True
