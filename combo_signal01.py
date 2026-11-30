"""COMBO SIGNAL V0.1 LIGHT: standalone vs paired indicator event study; no orders."""
import csv,io,math,statistics,threading,time
from concurrent.futures import ThreadPoolExecutor,as_completed
from urllib.parse import parse_qs
from market_cycle03 import collect
from datetime import datetime
VERSION="BITHUMB COMBO SIGNAL V0.1 LIGHT"
D=86400
LOCK=threading.Lock()
STATE=dict(status="idle",phase="대기",done=0,total=0,summary=[],details=[],errors=[])
HORIZONS=(2,4,8)
FACTORS={"A0":"A 기본: RSI 70 상향","A1":"A 조합: RSI + 상승 20이평","B0":"B 기본: 5/20 골든크로스","B1":"B 조합: 골든크로스 + 거래량","C0":"C 기본: 볼밴 하단 접촉","C1":"C 조합: 볼밴 + RSI 30 미만","C2":"C 확인: 다음 봉 반등","D0":"D 기본: 박스권","D1":"D 조합: 박스권 + OBV 상승","D2":"D 확인: 3봉 내 상단 돌파"}
def patch(**kw):
    with LOCK:STATE.update(kw)
def pct(a,b):return 100*(a/b-1)
def average(xs):return statistics.fmean(xs) if xs else None
def med(xs):return statistics.median(xs) if xs else None
def seq(by,t,n,step):
    rr=[by.get(k) for k in range(t-n*step,t,step)]
    return rr if all(r is not None for r in rr) else None
def fee_return(x,f):
    return 100*((1+x/100)*(1-f)/(1+f)-1)
def rsi(c,n=14):
    d=[b-a for a,b in zip(c,c[1:])]
    u=average([max(x,0) for x in d[:n]]);v=average([max(-x,0) for x in d[:n]])
    for x in d[n:]:
        u=(u*(n-1)+max(x,0))/n;v=(v*(n-1)+max(-x,0))/n
    return 100-100/(1+u/v) if v else (100 if u else 50)
def flags(rr):
    c=[r[4] for r in rr];p=c[-1]
    r=rsi(c);rp=rsi(c[:-1]);ma20=average(c[-20:]);prev20=average(c[-21:-1])
    ma5=average(c[-5:]);prev5=average(c[-6:-1])
    vm=average([r[5] for r in rr[-21:-1]])
    vr=rr[-1][5]/vm if vm>0 else 0
    lower=ma20-2*statistics.pstdev(c[-20:])
    # 12 closed bars: price range and net displacement, normalized OBV change.
    box=rr[-12:];hi=max(x[2] for x in box);lo=min(x[3] for x in box)
    bw=100*(hi/lo-1);disp=abs(pct(p,box[0][1]))
    signed=[(1 if x[4]>y[4] else -1 if x[4]<y[4] else 0)*x[5] for y,x in zip(rr[-13:-1],box)]
    tv=sum(x[5] for x in box);obv=sum(signed)/tv if tv>0 else 0
    a=rp<70<=r;b=prev5<=prev20 and ma5>ma20;c0=rr[-1][3]<=lower;d=bw<=5 and disp<=2
    return dict(A0=a,A1=a and p>ma20 and ma20>prev20,B0=b,B1=b and vr>=1.5,C0=c0,C1=c0 and r<30,D0=d,D1=d and obv>=.20 and sum(signed[:6])>0 and sum(signed[6:])>0,rsi=r,prev_rsi=rp,ma20=ma20,ma20_prev=prev20,ma5=ma5,volume_ratio=vr,bb_lower=lower,box_width_pct=bw,box_displacement_pct=disp,box_high=hi,box_low=lo,obv_ratio=obv)
def analyze(coins,btc,markets,start,cut,ctx,unit,minimum):
    step=unit*60;liqn=max(1,D//step);need=max(35,liqn)
    coverage=[];events=[];details=[]
    for m,by in coins.items():
        if not by:continue
        oldest=min(by);last={f:-10**15 for f in ("A","B","C","D")}
        cv=dict(record_type="coverage_signal",market=m,eligible=0,past_complete=0,liquid=0,signal_anchors=0,confirm_missing=0,**{f:0 for f in FACTORS})
        for t in range(start,cut-11*step+1,step):
            if oldest+step>t-14*D:continue
            cv["eligible"]+=1
            rr=seq(by,t,need,step)
            if not rr:continue
            cv["past_complete"]+=1
            turnover=sum(x[6] for x in rr[-liqn:])
            if turnover<minimum:continue
            cv["liquid"]+=1
            z=flags(rr[-35:]);selected=[]
            for fam in ("A","B","C","D"):
                if not z[fam+"0"] or t-last[fam]<11*step:continue
                last[fam]=t;selected.append((fam+"0",t))
                if z[fam+"1"]:selected.append((fam+"1",t))
                if fam=="C" and z["C1"]:
                    conf=by.get(t)
                    if not conf:cv["confirm_missing"]+=1
                    elif conf[4]>rr[-1][4] and conf[4]>conf[1] and conf[4]>z["bb_lower"]:selected.append(("C2",t+step))
                if fam=="D" and z["D1"]:
                    for k in range(3):
                        conf=by.get(t+k*step)
                        if not conf:cv["confirm_missing"]+=1;break
                        if conf[4]>z["box_high"]:
                            selected.append(("D2",t+(k+1)*step));break
            if not selected:continue
            cv["signal_anchors"]+=1
            br=seq(btc,t,7,step)
            regime="UNKNOWN"
            if br:
                v=pct(br[-1][4],br[0][4]);regime="UP" if v>0 else "DOWN" if v<0 else "FLAT"
            details.append(dict(record_type="signal",market=m,ts=t,time=ctx["iso"](t),unit_minutes=unit,regime=regime,turnover24=turnover,selected="|".join(f for f,e in selected),**z))
            for f,entry in selected:
                cv[f]+=1
                for h in HORIZONS:
                    path=seq(by,entry+h*step,h,step)
                    row=dict(record_type="event",market=m,ts=t,time=ctx["iso"](t),entry_ts=entry,entry_time=ctx["iso"](entry),unit_minutes=unit,factor=f,regime=regime,horizon=h,complete=bool(path),**{k:z[k] for k in ("A0","A1","B0","B1","C0","C1","D0","D1")})
                    if path:
                        price=path[0][1];gross=pct(path[-1][4],price)
                        row.update(entry_price=price,exit_price=path[-1][4],gross=gross,net08=fee_return(gross,.0004),net50=fee_return(gross,.0025),mae=min(0,pct(min(x[3] for x in path),price)),mfe=max(0,pct(max(x[2] for x in path),price)))
                    events.append(row)
        coverage.append(cv)
    return coverage,events,details
def summarize(events,start,cut):
    out=[];split=start+(cut-start)//2
    for scope in ("ALL","EARLY","LATE","UP","DOWN"):
        for factor,label in FACTORS.items():
            for h in HORIZONS:
                rr=[r for r in events if r["factor"]==factor and r["horizon"]==h and (scope=="ALL" or scope=="EARLY" and r["ts"]<split or scope=="LATE" and r["ts"]>=split or scope in ("UP","DOWN") and r["regime"]==scope)]
                vv=[r for r in rr if r["complete"]]
                ns=[r["net08"] for r in vv];ns50=[r["net50"] for r in vv]
                trim=max(1,math.ceil(.05*len(vv))) if len(vv)>=2 else 0
                byday={}
                for r in vv:byday.setdefault((r["ts"]+9*3600)//D,[]).append(r["net08"])
                # Baseline-only comparator, same causal parent opportunities, not independent samples.
                excl=[]
                if factor in ("A1","B1","C1","D1"):
                    parent=factor[0]+"0"
                    excl=[r for r in events if r["factor"]==parent and r["horizon"]==h and r["complete"] and not r[factor] and (scope=="ALL" or scope=="EARLY" and r["ts"]<split or scope=="LATE" and r["ts"]>=split or scope in ("UP","DOWN") and r["regime"]==scope)]
                out.append(dict(record_type="summary",scope=scope,cohort="COMPLETE",factor=factor,label=label,horizon=h,signals=len(rr),valid=len(vv),missing=len(rr)-len(vv),coverage_pct=100*len(vv)/len(rr) if rr else None,
                    signal_days=len({(r["ts"]+9*3600)//D for r in rr}),unique_markets=len({r["market"] for r in rr}),gross=average([r["gross"] for r in vv]),net08=average(ns),net50=average(ns50),median08=med(ns),median50=med(ns50),win08=100*sum(x>0 for x in ns)/len(ns) if ns else None,
                    win50=100*sum(x>0 for x in ns50)/len(ns50) if ns50 else None,trim_n=len(vv)-trim if trim else 0,trim08=average(sorted(ns)[:-trim]) if trim else None,trim50=average(sorted(ns50)[:-trim]) if trim else None,
                    daily_equal_net08=average([average(v) for v in byday.values()]),avg_mae=average([r["mae"] for r in vv]),avg_mfe=average([r["mfe"] for r in vv]),baseline_only_n=len(excl),baseline_only_net08=average([r["net08"] for r in excl]),baseline_only_net50=average([r["net50"] for r in excl])))
    return out
def run(ctx,days,mode,precision,unit,minimum):
    begin=time.monotonic()
    try:
        ref=int(datetime(2026,11,30,0,0,tzinfo=ctx["KST"]).timestamp())
        step=unit*60;ref=(ref//step)*step
        cut=ref-90*D if precision=="holdout" else ref;start=cut-days*D
        warm=max(17*D,40*step)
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
        patch(phase="A/B/C/D 개별 및 조합 검증")
        cvt,tl,details=analyze(coins,btc,markets,start,cut,ctx,unit,minimum);summary=summarize(tl,start,cut)
        meta=dict(record_type="settings",version=VERSION,days=days,mode=mode,period=precision,universe=len(markets),total_universe=total,start=ctx["iso"](start),end=ctx["iso"](cut),raw_signals=sum(r["eligible"] for r in cvt),selected_signals=sum(r["past_complete"] for r in cvt),unit_minutes=unit,turnover_min=minimum,signal_anchors=sum(r["signal_anchors"] for r in cvt),elapsed_seconds=round(time.monotonic()-begin,1),
            notes="Exploratory fixed conditions. A RSI14 crosses 70, A1 price above rising SMA20. B SMA5 crosses SMA20, B1 volume >=1.5x prior20 mean. C low touches BB20 lower (2 population SD), C1 RSI14 below30, C2 next bullish candle closes higher and above original lower band. D prior12 closed bars range <=5% and absolute open-to-close displacement <=2%, D1 normalized signed OBV change >=20% and positive in both six-bar halves, D2 first close above original box high within next3 bars. RSI calculated on rolling35 completed bars, prior RSI on34. SMA20 refers to selected timeframe (daily =20 days). Baseline triggers per family use 11-bar cooldown shared with paired subset, no hindsight. Cross-family flags stored at every emitted signal for later synergy research; no cross-family combinations optimized now. Require max(35,24h bars) consecutive observed past bars, 14d observed history, selected 24h turnover floor. Current KRW alt universe, stablecoins/BTC excluded, systematic alphabetical80 or all. 2/4/8 selected-bar open-to-close outcomes; missing bars not invented, confirmation missing separately counted. BTC six-bar direction at parent signal. Fees 0.08/0.50 roundtrip proxy, no slippage or SL/TP; overlapping cross-family and cross-coin events, not portfolio results. Top5% removal diagnostic only. Baseline-only comparator excludes paired condition. Fixed historic periods, not independent of prior research, survivorship bias remains. No orders")
        allrows=[meta]+summary+cvt+tl+details+coverage+errors
        fields=list(dict.fromkeys(k for r in allrows for k in r));buf=io.StringIO();w=csv.DictWriter(buf,fieldnames=fields);w.writeheader();w.writerows(allrows)
        name="BITHUMB_COMBO_SIGNAL_V0_1_LIGHT_"+str(days)+"D_"+str(unit)+"M_"+mode.upper()+"_"+precision.upper()+"_"+ctx["now"]().astimezone(ctx["KST"]).strftime("%Y%m%d%H%M")+".csv"
        patch(status="done",phase="완료",summary=summary,meta=meta,errors=errors,error_count=len(errors),csv_bytes=("\ufeff"+buf.getvalue()).encode(),csv_name=name,elapsed=round(time.monotonic()-begin,1))
    except Exception as e:patch(status="error",phase="실패",errors=[dict(error=repr(e))],error_count=1)
def start(ctx,days,mode,precision,unit,minimum):
    with LOCK:
        if STATE["status"]=="running":return False
        STATE.clear();STATE.update(status="running",phase="준비",done=0,total=0,summary=[],errors=[],error_count=0,scan_id=str(time.time_ns()))
    threading.Thread(target=run,args=(ctx,days,mode,precision,unit,minimum),daemon=True).start();return True
HTML=r"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BITHUMB COMBO SIGNAL V0.1 LIGHT</title><style>
*{box-sizing:border-box}[hidden]{display:none!important}body{max-width:900px;margin:auto;padding:14px;background:#f5f8f7;color:#172a23;font:14px/1.6 system-ui}section{background:white;border:1px solid #d7e3dd;border-radius:12px;margin:12px 0;padding:14px}h1{font-size:23px}h2{font-size:17px}small{display:block;color:#53645d}button,a,select{font:inherit;border:1px solid #a8bfb3;border-radius:8px;padding:10px;background:white;color:#176345;text-decoration:none;display:inline-block;margin:4px 0}button{background:#176345;color:white;width:100%}button:disabled{opacity:.5}progress{width:100%}pre{white-space:pre-wrap;color:#b33b39}.scroll{overflow:auto}table{border-collapse:collapse;white-space:nowrap;width:100%;font-size:12px}td,th{padding:7px;border-bottom:1px solid #ddd;text-align:right}td:first-child,th:first-child{text-align:left}</style>
<h1>BITHUMB COMBO SIGNAL V0.1 LIGHT</h1><small>A/B/C/D 단독·조합 비교 · 자동 주문 없음</small><a href="/live29">← 통합 LIVE</a>
<section><label>시간봉 <select id="unit"><option value="5">5분</option><option value="15">15분</option><option value="60" selected>1시간</option><option value="240">4시간</option><option value="1440">일봉</option></select></label> <label>24h 거래대금 <select id="minimum"><option value="0">없음</option><option value="50000000">5천만원</option><option value="100000000" selected>1억원</option></select></label> <label>기간 <select id="days"><option value="15">15일</option><option value="30" selected>30일</option><option value="90">90일</option></select></label> <label>대상 <select id="mode"><option value="sample">80종목</option><option value="all">전체 KRW 알트</option></select></label> <label>기간 구분 <select id="precision"><option value="holdout">이전 (9/1 이전)</option><option value="recent">최근 (11/30 이전)</option></select></label><button id="go">조합 검증 시작</button><p id="phase">대기</p><progress id="bar" max="1" value="0"></progress><p id="info"></p><pre id="errors"></pre><small>A RSI70 상향 + 상승20이평 · B 5/20 골든크로스 + 거래량1.5배 · C 볼밴 하단 + RSI30 미만 및 반등 확인 · D 12봉 박스권 + OBV 상승 및 돌파 확인. 5분은 15일/80종목, 15분은 15·30일/80종목만 가능. 저시간봉 수집은 오래 걸릴 수 있음.</small></section>
<section><h2>개별 지표와 조합 비교</h2><label>구간 <select id="scope"><option>ALL</option><option>EARLY</option><option>LATE</option><option>UP</option><option>DOWN</option></select></label> <label>경과 <select id="h"><option value="2">2봉</option><option value="4" selected>4봉</option><option value="8">8봉</option></select></label><label>데이터 <select id="fee"><option value="COMPLETE">미래 봉 완전</option></select></label><div class="scroll"><table id="summary"></table></div><p id="groups"></p><small>0=기본지표, 1=조합, 2=확인 진입. 동일 부모 신호에서 조합 여부를 비교. 2/4/8봉 보유, SL/TP 없음. 순수익은 왕복 0.08/0.50%. 일봉만 실제 20일선, 나머지는 해당 시간봉 20이평. CSV에 동시 충족 플래그도 기록. 실제 포트폴리오 아님.</small><a id="csv" hidden>전체 CSV 받기</a></section>
<script>
const $=x=>document.getElementById(x);let data=[],loaded=null,busy=false,starting=false;
const f=v=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(2):'—';
function table(id,heads,rows){let h=$(id);h.replaceChildren();for(let [i,r] of [heads,...rows].entries()){let tr=document.createElement('tr');for(let v of r){let c=document.createElement(i?'td':'th');c.textContent=v??'—';tr.append(c)}h.append(tr)}}
function draw(){let s=$('scope').value,h=Number($('h').value),co=$('fee').value;let rs=data.filter(r=>r.scope===s&&r.horizon===h&&r.cohort===co);table('summary',['유형','유효/전체','순0.08%','순0.50%','중앙값0.08%','승률0.08%','상위5% 제외0.08%','상위5% 제외0.50%','평균 최대불리%','평균 최대유리%','신호일','종목수','조합 미충족 수','미충족 순0.08%'],rs.map(r=>[r.label,r.valid+'/'+r.signals,f(r.net08),f(r.net50),f(r.median08),f(r.win08),f(r.trim08),f(r.trim50),f(r.avg_mae),f(r.avg_mfe),r.signal_days,r.unique_markets,r.baseline_only_n,f(r.baseline_only_net08)]));$('groups').textContent='상위5% 제외는 사후 진단. 조합 미충족은 동일 기본 신호에서 보조조건이 없었던 사례. 확인 진입은 시점이 달라 직접 인과 비교 불가.'}
$('scope').onchange=$('h').onchange=$('fee').onchange=draw;
function opts(){let u=+$('unit').value;for(let o of $('days').options)o.disabled=(u===5&&o.value!=='15')||(u===15&&o.value==='90');if($('days').selectedOptions[0].disabled)$('days').value='15';$('mode').options[1].disabled=u<60||$('days').value==='90';if($('mode').options[1].disabled)$('mode').value='sample'}
$('days').onchange=$('unit').onchange=opts;opts();
async function poll(){if(busy||starting)return;busy=true;try{let r=await fetch('/combo01/status',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);let s=await r.json();$('go').disabled=$('days').disabled=$('mode').disabled=$('precision').disabled=$('unit').disabled=$('minimum').disabled=s.status==='running';$('phase').textContent=s.phase+' '+s.done+'/'+s.total;$('bar').max=Math.max(1,s.total);$('bar').value=s.done;$('info').textContent=s.universe?'대상 '+s.universe+' · 오류 '+(s.error_count||0)+' · '+(s.elapsed??'—')+'초':'';$('errors').textContent=(s.error_preview||[]).map(e=>(e.market||'')+' '+e.error).join('\n');if(s.status==='done'&&loaded!==s.scan_id){let rr=await fetch('/combo01/results',{cache:'no-store'});if(!rr.ok)throw Error('결과 HTTP '+rr.status);let d=await rr.json();if(d.scan_id!==s.scan_id)return;loaded=s.scan_id;data=d.summary;draw();$('csv').href='/combo01/csv?scan_id='+encodeURIComponent(loaded);$('csv').hidden=false;$('info').textContent+=' · '+d.meta.start+' ~ '+d.meta.end+' · 연속봉 충족 '+d.meta.selected_signals+'/'+d.meta.raw_signals+' · 신호 시점 '+d.meta.signal_anchors}}catch(e){$('phase').textContent='연결 오류: '+e.message}finally{busy=false}}
$('go').onclick=async()=>{if(starting||busy)return;starting=true;$('go').disabled=true;try{let r=await fetch('/combo01/start?mode='+$('mode').value+'&days='+$('days').value+'&precision='+$('precision').value+'&unit='+$('unit').value+'&minimum='+$('minimum').value,{method:'POST'});if(!r.ok||!(await r.json()).started)throw Error('검색 실행 중');loaded=null;$('csv').hidden=true;$('summary').replaceChildren()}catch(e){$('phase').textContent=e.message}finally{starting=false;poll()}};poll();setInterval(poll,2000);
</script></html>"""
def handle(h,u,ctx,post=False):
    p=u.path
    if not(p=="/combo01" or p.startswith("/combo01/")):return False
    q=parse_qs(u.query)
    if post and p=="/combo01/start":
        mode=q.get("mode",["sample"])[0];days=q.get("days",["30"])[0];precision=q.get("precision",["holdout"])[0]
        unit=q.get("unit",["60"])[0];minimum=q.get("minimum",["100000000"])[0]
        if unit not in ("5","15","60","240","1440") or minimum not in ("0","50000000","100000000") or (unit=="5" and days!="15") or (unit=="15" and days=="90") or (unit in ("5","15") and mode=="all") or precision not in ("holdout","recent") or mode not in ("all","sample") or days not in ("15","30","90") or (days=="90" and mode=="all"):h.js({"error":"invalid options"},400)
        else:h.js({"started":start(ctx,int(days),mode,precision,int(unit),int(minimum))})
    elif not post and p=="/combo01":h.send(HTML,"text/html; charset=utf-8")
    elif not post and p=="/combo01/status":
        with LOCK:
            d={k:v for k,v in STATE.items() if k not in ("summary","details","errors","csv_bytes","meta")};d["error_preview"]=STATE["errors"][:8]
        h.js(d)
    elif not post and p=="/combo01/results":
        with LOCK:d=dict(scan_id=STATE.get("scan_id"),summary=STATE["summary"],meta=STATE.get("meta",{}))
        h.js(d)
    elif not post and p=="/combo01/csv":
        with LOCK:
            ok=STATE["status"]=="done" and q.get("scan_id",[""])[0]==STATE.get("scan_id");b=STATE.get("csv_bytes");name=STATE.get("csv_name")
        if not ok or not b:h.js({"error":"scan again"},409)
        else:h.send(b,"text/csv; charset=utf-8",filename=name)
    else:h.js({"error":"not found"},404)
    return True
