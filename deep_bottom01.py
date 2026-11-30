"""DEEP BOTTOM V0.1.1 LIGHT: 60 calendar days drawdown, bottom score event study."""
import csv,io,math,statistics,threading,time
from collections import deque
from concurrent.futures import ThreadPoolExecutor,as_completed
from urllib.parse import parse_qs
from market_cycle03 import collect
from datetime import datetime
VERSION="BITHUMB DEEP BOTTOM V0.1.1 LIGHT"
D=86400
HORIZONS=(4,24,72,168)
FACTORS={"BASE":"0~2점 기준군","WATCH":"3점 WATCH","STRONG":"4점 STRONG WATCH","BUY":"5~7점 BUY 후보","EMA":"BUY 이후 EMA200 돌파"}
LOCK=threading.Lock()
STATE=dict(status="idle",phase="대기",done=0,total=0,summary=[],details=[],errors=[])
def patch(**kw):
    with LOCK:STATE.update(kw)
def pct(a,b):return 100*(a/b-1)
def avg(xs):return statistics.fmean(xs) if xs else None
def med(xs):return statistics.median(xs) if xs else None
def seq(by,t,n,step):
    rr=[by.get(k) for k in range(t-n*step,t,step)]
    return rr if all(r is not None for r in rr) else None
def fee_return(x,f):return 100*((1+x/100)*(1-f)/(1+f)-1)
def ema(c,n):
    v=avg(c[:n]);out=[None]*(n-1)+[v]
    for x in c[n:]:
        v+=(x-v)*2/(n+1);out.append(v)
    return out
def rsi_series(c,n=14):
    d=[b-a for a,b in zip(c,c[1:])]
    u=avg([max(x,0) for x in d[:n]]);v=avg([max(-x,0) for x in d[:n]])
    val=lambda:100-100/(1+u/v) if v else (100 if u else 50)
    out=[None]*n+[val()]
    for x in d[n:]:
        u=(u*(n-1)+max(x,0))/n;v=(v*(n-1)+max(-x,0))/n;out.append(val())
    return out
def score_flags(rr,n3):
    c=[x[4] for x in rr];rs=rsi_series(c)
    recent=rs[-n3:]
    ratios=[]
    for j in range(len(rr)-n3,len(rr)):
        prev=avg([x[5] for x in rr[j-20:j]])
        ratios.append(rr[j][5]/prev if prev>0 else 0)
    lower=lambda j:avg(c[j-19:j+1])-2*statistics.pstdev(c[j-19:j+1])
    bb=any(rr[j][3]<lower(j) and c[j]<lower(j) for j in range(len(rr)-min(n3+1,len(rr)-20),len(rr)-1)) and c[-1]>=lower(len(rr)-1)
    e12=ema(c,12);e26=ema(c,26);mac=[e12[j]-e26[j] for j in range(25,len(c))];sig=ema(mac,9);hist=[a-b for a,b in zip(mac,sig) if b is not None]
    signed=[(1 if b[4]>a[4] else -1 if b[4]<a[4] else 0)*b[5] for a,b in zip(rr[-7:-1],rr[-6:])]
    z=dict(rsi_oversold=min(recent)<=30,rsi_rising=rs[-1]>rs[-2],volume_surge=max(ratios)>=2,
           higher_lows=rr[-3][3]<rr[-2][3]<rr[-1][3],bb_reentry=bb,
           macd_improve=hist[-4]<hist[-3]<hist[-2]<hist[-1],
           obv_turn=sum(signed[:3])<=0 and sum(signed[3:])>0)
    z["score"]=sum(z.values());z.update(rsi=rs[-1],rsi_min3d=min(recent),vol_ratio_max3d=max(ratios),macd_hist=hist[-1],obv_recent=sum(signed[3:]))
    return z
def analyze(coins,btc,markets,start,cut,ctx,unit,minimum):
    step=unit*60;n60=60*D//step;n14=14*D//step;n3=3*D//step;need=max(40+n3,D//step)
    coverage=[];events=[];details=[]
    for m,by in coins.items():
        if not by:continue
        keys=sorted(k for k in by if (cut-k)%step==0 and k<cut)
        if not keys:continue
        high=deque();low=deque();i60=i14=0;last={f:-10**15 for f in FACTORS}
        last_buy=None;prev_k=None;prev_price=None;ema200=None;seed=[];run_n=0
        cv=dict(record_type="coverage_signal",market=m,eligible=0,history60_ok=0,history14_ok=0,past_complete=0,liquid=0,deep=0,near_bottom=0,signal_anchors=0,ema_available=0,**{f:0 for f in FACTORS})
        for i,k in enumerate(keys):
            row=by[k];t=k+step;p=row[4]
            previous_ema=ema200
            consecutive=prev_k is not None and k-prev_k==step
            if not consecutive:
                seed=[];ema200=None;previous_ema=None;run_n=0
            run_n+=1
            if ema200 is None:
                seed.append(p)
                if len(seed)==200:ema200=avg(seed);seed=[]
            else:ema200+=(p-ema200)*2/201
            crossed=bool(previous_ema is not None and ema200 is not None and consecutive and prev_price<=previous_ema and p>ema200)
            prev_k=k;prev_price=p
            while high and high[-1][1]<=row[2]:high.pop()
            high.append((k,row[2]))
            while low and low[-1][1]>=row[3]:low.pop()
            low.append((k,row[3]))
            while high and high[0][0]<t-60*D:high.popleft()
            while low and low[0][0]<t-14*D:low.popleft()
            while i60<=i and keys[i60]<t-60*D:i60+=1
            while i14<=i and keys[i14]<t-14*D:i14+=1
            if t<start or t+7*D>cut:continue
            if keys[0]>t-60*D:continue
            cv["eligible"]+=1
            count60=i-i60+1;count14=i-i14+1
            # Strict observed 60 calendar days, no synthetic gaps.
            if count60!=n60:continue
            cv["history60_ok"]+=1
            if count14!=n14:continue
            cv["history14_ok"]+=1
            rr=seq(by,t,need,step)
            if not rr:continue
            cv["past_complete"]+=1
            turnover=sum(x[6] for x in rr[-(D//step):])
            if turnover<minimum:continue
            cv["liquid"]+=1
            dd=pct(p,high[0][1]);dist=pct(p,low[0][1])
            depth="40-50" if dd>-50 else "50-60" if dd>-60 else "60-70" if dd>-70 else "70+"
            if ema200 is not None:cv["ema_available"]+=1
            br=seq(btc,t,24*3600//step+1,step)
            regime="UNKNOWN" if not br else "UP" if br[-1][4]>br[0][4] else "DOWN" if br[-1][4]<br[0][4] else "FLAT"
            selected=[]
            # EMA confirmation is a separate causal comparison: first cross within 7 days after an emitted BUY.
            if last_buy is not None and 0<t-last_buy["ts"]<=7*D and crossed and t-last["EMA"]>=7*D:
                z=dict(last_buy);z.update(ema200=ema200,ema_origin_ts=last_buy["ts"])
                selected.append(("EMA",z));last["EMA"]=t;last_buy=None
            if dd<=-40:
                cv["deep"]+=1
                if dist<=5:
                    cv["near_bottom"]+=1
                    z=score_flags(rr,n3)
                    z.update(drawdown60_pct=dd,distance14low_pct=dist,high60=high[0][1],low14=low[0][1],depth=depth,turnover24=turnover,ema200=ema200,ema_cross_now=crossed)
                    sc=z["score"];f="BASE" if sc<=2 else "WATCH" if sc==3 else "STRONG" if sc==4 else "BUY"
                    # Exclusive grade at this snapshot; separate grade cooldown allows upgrades.
                    if t-last[f]>=7*D:
                        last[f]=t;selected.append((f,z))
                        if f=="BUY":last_buy=dict(z,ts=t)
            if not selected:continue
            cv["signal_anchors"]+=1
            for f,z in selected:
                cv[f]+=1
                details.append(dict(z,record_type="signal",market=m,ts=t,time=ctx["iso"](t),unit_minutes=unit,factor=f,regime=regime,entry_signal_price=p))
                for h in HORIZONS:
                    if h*3600<step or (h*3600)%step:continue
                    path=seq(by,t+h*3600,h*3600//step,step)
                    e=dict(z,record_type="event",market=m,ts=t,time=ctx["iso"](t),unit_minutes=unit,factor=f,regime=regime,horizon=h,complete=bool(path))
                    if path:
                        price=path[0][1];g=pct(path[-1][4],price)
                        e.update(entry_price=price,exit_price=path[-1][4],gross=g,net08=fee_return(g,.0004),net50=fee_return(g,.0025),mae=min(0,pct(min(x[3] for x in path),price)),mfe=max(0,pct(max(x[2] for x in path),price)))
                    events.append(e)
        coverage.append(cv)
    return coverage,events,details
def summarize(events,start,cut):
    out=[];split=start+(cut-start)//2
    for scope in ("ALL","EARLY","LATE","UP","DOWN","40-50","50-60","60-70","70+"):
        for factor,label in FACTORS.items():
            for h in HORIZONS:
                rr=[r for r in events if r["factor"]==factor and r["horizon"]==h and (scope=="ALL" or scope=="EARLY" and r["ts"]<split or scope=="LATE" and r["ts"]>=split or scope in ("UP","DOWN") and r["regime"]==scope or r["depth"]==scope)]
                vv=[r for r in rr if r["complete"]];ns=[r["net08"] for r in vv];ns50=[r["net50"] for r in vv]
                trim=max(1,math.ceil(.05*len(vv))) if len(vv)>=2 else 0
                out.append(dict(record_type="summary",scope=scope,cohort="COMPLETE",factor=factor,label=label,horizon=h,signals=len(rr),valid=len(vv),missing=len(rr)-len(vv),coverage_pct=100*len(vv)/len(rr) if rr else None,
                    signal_days=len({(r["ts"]+9*3600)//D for r in rr}),unique_markets=len({r["market"] for r in rr}),gross=avg([r["gross"] for r in vv]),net08=avg(ns),net50=avg(ns50),median08=med(ns),median50=med(ns50),win08=100*sum(x>0 for x in ns)/len(ns) if ns else None,
                    win50=100*sum(x>0 for x in ns50)/len(ns50) if ns50 else None,trim_n=len(vv)-trim if trim else 0,trim08=avg(sorted(ns)[:-trim]) if trim else None,trim50=avg(sorted(ns50)[:-trim]) if trim else None,
                    avg_mae=avg([r["mae"] for r in vv]),avg_mfe=avg([r["mfe"] for r in vv]),hit10_pct=100*sum(r["mfe"]>=10 for r in vv)/len(vv) if vv else None,hit20_pct=100*sum(r["mfe"]>=20 for r in vv)/len(vv) if vv else None,hit50_pct=100*sum(r["mfe"]>=50 for r in vv)/len(vv) if vv else None))
    return out
def run(ctx,days,mode,precision,unit,minimum):
    begin=time.monotonic()
    try:
        ref=int(datetime(2026,11,30,0,0,tzinfo=ctx["KST"]).timestamp())
        step=unit*60
        # Bithumb 4h candles are anchored at KST midnight (UTC offset 3h mod 4h).
        # Daily candles are UTC midnight; hourly candles are whole UTC hours.
        offset=3*3600 if unit==240 else 0
        ref=((ref-offset)//step)*step+offset
        cut=ref-90*D if precision=="holdout" else ref;start=cut-days*D
        warm=max(65*D,220*step)
        markets=sorted({r["market"] for r in ctx["api"]("market/all") if r["market"].startswith("KRW-") and r["market"][4:] not in ctx["STABLE"] and r["market"]!="KRW-BTC"})
        total=len(markets)
        if mode=="sample" and total>80:markets=[markets[i*total//80] for i in range(80)]
        if not markets:raise ValueError("시장 목록 없음")
        patch(phase="선택 시간봉 데이터 수집",total=len(markets),universe=len(markets),days=days,mode=mode)
        btc,bc=collect("KRW-BTC",unit,cut,start-warm,ctx,repair_limit=2)
        coins={};coverage=[dict(record_type="coverage",market="KRW-BTC",**bc)];errors=[]
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs={pool.submit(collect,m,unit,cut,start-warm,ctx,repair_limit=2):m for m in markets}
            for f in as_completed(jobs):
                m=jobs[f]
                try:by,cv=f.result();coins[m]=by;coverage.append(dict(record_type="coverage",market=m,**cv))
                except Exception as e:errors.append(dict(record_type="error",market=m,error=repr(e)))
                with LOCK:STATE["done"]+=1;STATE["error_count"]=len(errors)
        patch(phase="60일 고점 대비 하락 및 바닥점수 검증")
        cvt,tl,details=analyze(coins,btc,markets,start,cut,ctx,unit,minimum);summary=summarize(tl,start,cut)
        meta=dict(record_type="settings",version=VERSION,days=days,mode=mode,period=precision,universe=len(markets),total_universe=total,start=ctx["iso"](start),end=ctx["iso"](cut),raw_signals=sum(r["eligible"] for r in cvt),selected_signals=sum(r["history60_ok"] for r in cvt),deep_count=sum(r["deep"] for r in cvt),near_bottom_count=sum(r["near_bottom"] for r in cvt),unit_minutes=unit,grid_offset_seconds=offset,turnover_min=minimum,signal_anchors=sum(r["signal_anchors"] for r in cvt),elapsed_seconds=round(time.monotonic()-begin,1),
            notes="V0.1.1: correct Bithumb 4h KST midnight grid and use cut-relative candle alignment for collection, repairs and analysis. Strict 60 calendar day high and 14 calendar day low from complete actual selected-TF bars, missing bars excluded (not filled); 60d observed history. Close <=60% of trailing60d high and <=105% of trailing14d low. Score: any RSI14<=30 last3 calendar days; RSI rising vs previous bar; max volume ratio >=2 vs prior20 bar mean in last3d; three strictly rising lows; prior close and low below contemporaneous BB20 lower within last3d then current close back above lower; MACD histogram strictly rising across 4 values (3 increases); OBV signed volume previous3 nonpositive and latest3 positive. Rolling RSI/MACD computed on 40+3d bars. Grades mutually exclusive per signal: 0-2 baseline, 3 WATCH, 4 STRONG, >=5 BUY. Per-market per-grade 7d cooldown, higher grade may occur sooner. EMA200 seeded on 200 contiguous bars, reset at gap; first crossing within 7d of emitted BUY is separate delayed comparison, origin score/depth retained, no future information used. 4h/24h/72h/168h holding; daily omits 4h. All signal anchors end at cut minus7d to allow common horizon; no SL/TP, zero slippage, fee proxies 0.08/0.50%. Overlap across grades/coins; not portfolio. Current listing survivorship, strict coverage may exclude illiquid markets. Top5% trim is diagnostic. Fixed reused historical periods; no guarantee of bottom or profits. No orders")
        allrows=[meta]+summary+cvt+tl+details+coverage+errors
        fields=list(dict.fromkeys(k for r in allrows for k in r));buf=io.StringIO();w=csv.DictWriter(buf,fieldnames=fields);w.writeheader();w.writerows(allrows)
        name="BITHUMB_DEEP_BOTTOM_V0_1_1_LIGHT_"+str(days)+"D_"+str(unit)+"M_"+mode.upper()+"_"+precision.upper()+"_"+ctx["now"]().astimezone(ctx["KST"]).strftime("%Y%m%d%H%M")+".csv"
        patch(status="done",phase="완료",summary=summary,meta=meta,errors=errors,error_count=len(errors),csv_bytes=("\ufeff"+buf.getvalue()).encode(),csv_name=name,elapsed=round(time.monotonic()-begin,1))
    except Exception as e:patch(status="error",phase="실패",errors=[dict(error=repr(e))],error_count=1)
def start(ctx,days,mode,precision,unit,minimum):
    with LOCK:
        if STATE["status"]=="running":return False
        STATE.clear();STATE.update(status="running",phase="준비",done=0,total=0,summary=[],errors=[],error_count=0,scan_id=str(time.time_ns()))
    threading.Thread(target=run,args=(ctx,days,mode,precision,unit,minimum),daemon=True).start();return True
HTML=r"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BITHUMB DEEP BOTTOM V0.1.1 LIGHT</title><style>
*{box-sizing:border-box}[hidden]{display:none!important}body{max-width:900px;margin:auto;padding:14px;background:#f5f8f7;color:#172a23;font:14px/1.6 system-ui}section{background:white;border:1px solid #d7e3dd;border-radius:12px;margin:12px 0;padding:14px}h1{font-size:23px}h2{font-size:17px}small{display:block;color:#53645d}button,a,select{font:inherit;border:1px solid #a8bfb3;border-radius:8px;padding:10px;background:white;color:#176345;text-decoration:none;display:inline-block;margin:4px 0}button{background:#176345;color:white;width:100%}button:disabled{opacity:.5}progress{width:100%}pre{white-space:pre-wrap;color:#b33b39}.scroll{overflow:auto}table{border-collapse:collapse;white-space:nowrap;width:100%;font-size:12px}td,th{padding:7px;border-bottom:1px solid #ddd;text-align:right}td:first-child,th:first-child{text-align:left}</style>
<h1>BITHUMB DEEP BOTTOM V0.1.1 LIGHT</h1><small>60일 고점 대비 -40% 이하 · 14일 저점 +5% 이내 · 자동 주문 없음</small><a href="/live29">← 통합 LIVE</a>
<section><label>시간봉 <select id="unit"><option value="60">1시간</option><option value="240" selected>4시간</option><option value="1440">일봉</option></select></label> <label>24h 거래대금 <select id="minimum"><option value="0" selected>없음</option><option value="50000000">5천만원</option><option value="100000000">1억원</option></select></label> <label>기간 <select id="days"><option value="30" selected>30일</option><option value="90">90일</option><option value="180">180일</option><option value="365">365일</option></select></label> <label>대상 <select id="mode"><option value="sample">80종목</option><option value="all" selected>전체 KRW 알트</option></select></label> <label>기간 구분 <select id="precision"><option value="holdout">이전 (9/1 이전)</option><option value="recent">최근 (11/30 이전)</option></select></label><button id="go">극저점 검증 시작</button><p id="phase">대기</p><progress id="bar" max="1" value="0"></progress><p id="info"></p><pre id="errors"></pre><small>필수: 60일 최고가 대비 -40% 이하, 14일 최저가 +5% 이내. 실제 연속봉 60일 확보 필수. V0.1.1: 4시간봉 시간 기준 수정. RSI 과매도·상승, 거래량, 저점 상승, 볼밴 복귀, MACD, OBV 7점. 3 WATCH / 4 STRONG / 5~7 BUY 후보. 등급별 7일 중복 제한. 기간 말 7일은 추적기간 확보용으로 제외.</small></section>
<section><h2>등급 및 하락폭별 성과 비교</h2><label>구간 <select id="scope"><option>ALL</option><option>EARLY</option><option>LATE</option><option>UP</option><option>DOWN</option><option>40-50</option><option>50-60</option><option>60-70</option><option>70+</option></select></label> <label>경과 <select id="h"><option value="4">4시간</option><option value="24" selected>24시간</option><option value="72">3일</option><option value="168">7일</option></select></label><label>데이터 <select id="fee"><option value="COMPLETE">미래 봉 완전</option></select></label><div class="scroll"><table id="summary"></table></div><p id="groups"></p><small>0~2점은 비교군. WATCH/STRONG/BUY 후보는 서로 배타적 등급. EMA는 BUY 후보 이후 7일 이내 돌파 진입. 일봉은 4시간 결과 없음. 손절·익절 없음, 수수료 0.08/0.50%, 최고5% 제외는 사후 진단. 10/20/50% 도달은 장중 최고가 기준이며 확정 수익 아님.</small><a id="csv" hidden>전체 CSV 받기</a></section>
<script>
const $=x=>document.getElementById(x);let data=[],loaded=null,busy=false,starting=false;
const f=v=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(2):'—';
function table(id,heads,rows){let h=$(id);h.replaceChildren();for(let [i,r] of [heads,...rows].entries()){let tr=document.createElement('tr');for(let v of r){let c=document.createElement(i?'td':'th');c.textContent=v??'—';tr.append(c)}h.append(tr)}}
function draw(){let s=$('scope').value,h=Number($('h').value),co=$('fee').value;let rs=data.filter(r=>r.scope===s&&r.horizon===h&&r.cohort===co);table('summary',['유형','유효/전체','순0.08%','순0.50%','중앙값0.08%','승률0.08%','상위5% 제외0.08%','상위5% 제외0.50%','평균 최대불리%','평균 최대유리%','신호일','종목수','10% 도달%','20% 도달%','50% 도달%'],rs.map(r=>[r.label,r.valid+'/'+r.signals,f(r.net08),f(r.net50),f(r.median08),f(r.win08),f(r.trim08),f(r.trim50),f(r.avg_mae),f(r.avg_mfe),r.signal_days,r.unique_markets,f(r.hit10_pct),f(r.hit20_pct),f(r.hit50_pct)]));$('groups').textContent='하락폭 구간은 60일 고점 대비. EMA 비교군은 원래 BUY 신호의 하락폭 기준. 표본이 적으면 결론 보류.'}
$('scope').onchange=$('h').onchange=$('fee').onchange=draw;
function opts(){let u=+$('unit').value;$('mode').options[1].disabled=u===60&&+$('days').value>90;if($('mode').options[1].disabled)$('mode').value='sample';$('h').options[0].disabled=u===1440;if($('h').selectedOptions[0].disabled)$('h').value='24';draw()}
$('days').onchange=$('unit').onchange=opts;opts();
async function poll(){if(busy||starting)return;busy=true;try{let r=await fetch('/deepbottom01/status',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);let s=await r.json();$('go').disabled=$('days').disabled=$('mode').disabled=$('precision').disabled=$('unit').disabled=$('minimum').disabled=s.status==='running';$('phase').textContent=s.phase+' '+s.done+'/'+s.total;$('bar').max=Math.max(1,s.total);$('bar').value=s.done;$('info').textContent=s.universe?'대상 '+s.universe+' · 오류 '+(s.error_count||0)+' · '+(s.elapsed??'—')+'초':'';$('errors').textContent=(s.error_preview||[]).map(e=>(e.market||'')+' '+e.error).join('\n');if(s.status==='done'&&loaded!==s.scan_id){let rr=await fetch('/deepbottom01/results',{cache:'no-store'});if(!rr.ok)throw Error('결과 HTTP '+rr.status);let d=await rr.json();if(d.scan_id!==s.scan_id)return;loaded=s.scan_id;data=d.summary;draw();$('csv').href='/deepbottom01/csv?scan_id='+encodeURIComponent(loaded);$('csv').hidden=false;$('info').textContent+=' · '+d.meta.start+' ~ '+d.meta.end+' · 60일 완전봉 충족 '+d.meta.selected_signals+'/'+d.meta.raw_signals+' · 깊은하락 '+d.meta.deep_count+' · 저점부근 '+d.meta.near_bottom_count+' · 신호 시점 '+d.meta.signal_anchors}}catch(e){$('phase').textContent='연결 오류: '+e.message}finally{busy=false}}
$('go').onclick=async()=>{if(starting||busy)return;starting=true;$('go').disabled=true;try{let r=await fetch('/deepbottom01/start?mode='+$('mode').value+'&days='+$('days').value+'&precision='+$('precision').value+'&unit='+$('unit').value+'&minimum='+$('minimum').value,{method:'POST'});if(!r.ok||!(await r.json()).started)throw Error('검색 실행 중');loaded=null;$('csv').hidden=true;$('summary').replaceChildren()}catch(e){$('phase').textContent=e.message}finally{starting=false;poll()}};poll();setInterval(poll,2000);
</script></html>"""
def handle(h,u,ctx,post=False):
    p=u.path
    if not(p=="/deepbottom01" or p.startswith("/deepbottom01/")):return False
    q=parse_qs(u.query)
    if post and p=="/deepbottom01/start":
        mode=q.get("mode",["sample"])[0];days=q.get("days",["30"])[0];precision=q.get("precision",["holdout"])[0]
        unit=q.get("unit",["240"])[0];minimum=q.get("minimum",["0"])[0]
        if unit not in ("60","240","1440") or minimum not in ("0","50000000","100000000") or precision not in ("holdout","recent") or mode not in ("all","sample") or days not in ("30","90","180","365") or (unit=="60" and days in ("180","365") and mode=="all"):h.js({"error":"invalid options"},400)
        else:h.js({"started":start(ctx,int(days),mode,precision,int(unit),int(minimum))})
    elif not post and p=="/deepbottom01":h.send(HTML,"text/html; charset=utf-8")
    elif not post and p=="/deepbottom01/status":
        with LOCK:
            d={k:v for k,v in STATE.items() if k not in ("summary","details","errors","csv_bytes","meta")};d["error_preview"]=STATE["errors"][:8]
        h.js(d)
    elif not post and p=="/deepbottom01/results":
        with LOCK:d=dict(scan_id=STATE.get("scan_id"),summary=STATE["summary"],meta=STATE.get("meta",{}))
        h.js(d)
    elif not post and p=="/deepbottom01/csv":
        with LOCK:
            ok=STATE["status"]=="done" and q.get("scan_id",[""])[0]==STATE.get("scan_id");b=STATE.get("csv_bytes");name=STATE.get("csv_name")
        if not ok or not b:h.js({"error":"scan again"},409)
        else:h.send(b,"text/csv; charset=utf-8",filename=name)
    else:h.js({"error":"not found"},404)
    return True
