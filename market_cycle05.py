"""Market cycle V0.5: C gate and existing candidate rules, aligned 4h research."""
import csv,io,math,statistics,threading,time
from concurrent.futures import ThreadPoolExecutor,as_completed
from urllib.parse import parse_qs
from market_cycle03 import collect, snapshot, flags, net, med, validmap
from whale_reverse15 import features
VERSION="BITHUMB MARKET CYCLE V0.5"
DAY=86400;HOUR=3600;STEP=14400
LOCK=threading.Lock()
STATE=dict(status="idle",phase="대기",done=0,total=0,summary=[],gates=[],errors=[])
def patch(**kw):
    with LOCK:STATE.update(kw)
def gate_series(tl,start,cut,iso):
    active=None;next_id=0;gates=[];states={}
    for t in range(start,cut+1,STEP):
        z=tl[t];a,b,s=flags(z);_,pb,_=flags(tl.get(t-STEP))
        weak=any(tl.get(k,{}).get("usable") and tl[k]["above_ma5_pct"]<=30 for k in range(t-DAY,t,STEP))
        signal=weak and pb and s
        exited=False
        if active is not None:
            why="TIME48H" if t-active["entry_ts"]>=2*DAY else "DATA_GAP" if not z["usable"] else "WEAKNESS" if z["above_ma5_pct"]<50 or (z["up_bar_pct"]<35 and z["btc_ret_bar"]<0) else None
            if why or t==cut:
                active.update(exit_ts=t,exit_time=iso(t),exit_reason=why or "CENSORED",hours=(t-active["entry_ts"])//HOUR)
                gates.append(active);active=None;exited=True
        if not exited and active is None and signal and t<cut:
            next_id+=1;active=dict(record_type="gate",gate_id=next_id,entry_ts=t,entry_time=iso(t))
        state="UNKNOWN" if not z["usable"] else "IN" if active is not None else "OUT"
        states[t]=(state,active["gate_id"] if active is not None else None)
        z.update(gate_state=state,gate_id=states[t][1],signal_C=signal)
    return states,gates
def day_partial(daily,hour,t,anchor,ctx):
    d=t-((t-anchor)%DAY)
    past=[r for k,r in sorted(daily.items()) if k<d]
    rs=[hour.get(k) for k in range(d,t,HOUR)]
    if rs and any(r is None for r in rs):return d,None
    if rs:
        today=(d,rs[0][1],max(r[2] for r in rs),min(r[3] for r in rs),rs[-1][4],sum(r[5] for r in rs),sum(r[6] for r in rs))
    else:
        # At the daily boundary no new completed intraday candle exists; use last observed close.
        prev=daily.get(d-DAY)
        if not prev:return d,None
        p=prev[4];today=(d,p,p,p,p,0.,0.)
    return d,past+[today]
def candidates(m,by,start,cut,states,day_anchor,ctx):
    iso=ctx["iso"];candles=ctx["candles"];n=0;early=start-25*DAY
    daily=validmap(candles(m,1440,cut,200,pages=math.ceil((cut-early)/DAY/200)),ctx)
    dl=sorted(daily.values());day_set={}
    for d in range(start-((start-day_anchor)%DAY),cut,DAY):
        prior=[r for r in dl if r[0]<d]
        s=ctx["setup12"](prior,d)
        day_set[d]=bool(s and ctx["preset14_ok"](s,"D"))
    pre=[];oldest=min(by,default=cut)
    for t in range(start,cut,STEP):
        if oldest+STEP>t-14*DAY:continue
        d=t-((t-day_anchor)%DAY)
        bottom=day_set.get(d,False)
        # Same T415 pre-confirmation setup as live, using the boundary before the confirming 1h bar.
        why,s=ctx["trend21setup"](by,t-STEP,STEP)
        trend=bool(s)
        whale=False
        if all(k in by for k in range(t-43*STEP,t,STEP)):
            f=features(by,t);v=f["volume3_vs_prev3"]
            whale=f["watch"] and f["extra_count"]==4 and v is not None and v<=.5
        if bottom or trend or whale:pre.append((t,bottom,trend,whale))
    cov=dict(record_type="candidate_coverage",market=m,daily_bars=len(daily),pre_windows=len(pre),hour_bars=0,bottom_unknown=0,trend_unknown=0,whale_unknown=0,signals=0)
    if not pre:return [],cov
    # Fetch only markets with preliminary candidates. One native hourly history per such market.
    hstart=min(t for t,*_ in pre)-DAY-HOUR
    hour=validmap(candles(m,60,cut,200,pages=math.ceil((cut-hstart)/HOUR/200)),ctx)
    cov["hour_bars"]=len(hour);out=[];next_by={}
    for t,bottom,trend,whale in pre:
        d,dr=day_partial(daily,hour,t,day_anchor,ctx)
        kinds=[]
        if bottom:
            h=ctx["cross12"](hour,t)
            audit=ctx["spike141"](dr,d,lookback=20) if dr is not None else None
            if h is None or audit is None:cov["bottom_unknown"]+=1
            elif not audit["lookback_spike_excluded"]:
                kinds.append("BOTTOM_BUY" if h["cross"] else "BOTTOM_WATCH")
        if trend:
            why,s=ctx["trend20signal"](hour,by,t,"T415",t%STEP)
            if why=="history":cov["trend_unknown"]+=1
            elif why=="BUY":kinds.append("SCALP_BUY")
        if whale:
            audit=ctx["spike141"](dr,d,lookback=6) if dr is not None else None
            if audit is None:cov["whale_unknown"]+=1
            elif not audit["lookback_spike_excluded"]:kinds.append("WHALE_STRONG")
        for k in kinds:
            if t<next_by.get(k,0):continue
            next_by[k]=t+(9*DAY if k=="WHALE_STRONG" else DAY)
            gate,gid=states[t]
            z=dict(record_type="candidate",market=m,strategy=k,ts=t,time=iso(t),gate_state=gate,gate_id=gid)
            # Entry uses next native 4h opening, not the candle's future close. Same horizon for all groups.
            a=by.get(t)
            if a:
                z["entry_price"]=a[1]
                for hours in (4,12,24):
                    end=t+hours*HOUR
                    seq=[by.get(k0) for k0 in range(t,end,STEP)]
                    if end<=cut and all(r is not None for r in seq):
                        z["net"+str(hours)]=net(seq[-1][4],a[1])
                        z["low"+str(hours)]=min(0.,net(min(r[3] for r in seq),a[1]))
                        z["peak"+str(hours)]=net(max(r[2] for r in seq),a[1])
            out.append(z)
    cov["signals"]=len(out);return out,cov
def summary_rows(rows):
    out=[]
    for k in ("BOTTOM_BUY","BOTTOM_WATCH","SCALP_BUY","WHALE_STRONG"):
        for group in ("ALL","IN","OUT","UNKNOWN"):
            rr=[r for r in rows if r["strategy"]==k and (group=="ALL" or r["gate_state"]==group)]
            for h in (4,12,24):
                ok=[r for r in rr if "net"+str(h) in r];v=[r["net"+str(h)] for r in ok]
                out.append(dict(record_type="summary",strategy=k,gate_state=group,horizon_hours=h,signals=len(rr),valid=len(ok),
                    unique_markets=len({r["market"] for r in ok}),gate_episodes=len({r["gate_id"] for r in ok if r["gate_id"] is not None}),
                    mean_net=statistics.fmean(v) if v else None,median_net=med(v),
                    win_pct=100*sum(x>0 for x in v)/len(v) if v else None,
                    median_low=med([r["low"+str(h)] for r in ok]),worst_low=min((r["low"+str(h)] for r in ok),default=None)))
    return out
def run(ctx,days,mode):
    begin=time.monotonic()
    try:
        now=ctx["now"];iso=ctx["iso"];candles=ctx["candles"];end=int(now().timestamp())
        p4=candles("KRW-BTC",240,end,8,latest=True);pd=candles("KRW-BTC",1440,end,3,latest=True)
        if len(p4)<2 or len(pd)<2:raise ValueError("BTC 봉 경계 확인 실패")
        anchor=p4[-1][0]%STEP;da=pd[-1][0]%DAY
        cut=(end-anchor)//STEP*STEP+anchor
        if not any(r[0]==cut-STEP and ctx["r131valid"](r) for r in p4):raise ValueError("BTC 완료봉 부족")
        start=cut-days*DAY;earliest=start-16*DAY-STEP
        universe=sorted({r["market"] for r in ctx["api"]("market/all") if r["market"].startswith("KRW-") and r["market"][4:] not in ctx["STABLE"] and r["market"]!="KRW-BTC"})
        total=len(universe)
        if not total:raise ValueError("시장 목록 없음")
        # Same 80-market sample for candidate evaluation; gate can be full or sampled.
        sample=universe if total<=80 else [universe[i*total//80] for i in range(80)]
        gate_markets=universe if mode=="all" else sample
        patch(phase="1/3 시장 4시간봉 수집",done=0,total=len(gate_markets),universe=len(gate_markets),candidate_universe=len(sample),days=days,mode=mode,period_start=iso(start),data_end=iso(cut))
        btc,bc=collect("KRW-BTC",240,cut,earliest,ctx,repair_limit=3)
        coins={};oldest={};coverage=[dict(record_type="gate_coverage",market="KRW-BTC",**bc)];errors=[]
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs={pool.submit(collect,m,240,cut,earliest,ctx):m for m in gate_markets}
            for f in as_completed(jobs):
                m=jobs[f]
                try:
                    by,q=f.result()
                    if by:coins[m]=by;oldest[m]=min(by)
                    coverage.append(dict(record_type="gate_coverage",market=m,**q))
                except Exception as e:errors.append(dict(record_type="error",market=m,phase="gate",error=str(e)))
                with LOCK:STATE["done"]+=1;STATE["error_count"]=len(errors)
        times=range(start-DAY,cut+1,STEP);tl={}
        patch(phase="2/3 C형 시장 구간 계산",done=0,total=len(times))
        for i,t in enumerate(times,1):
            z,_=snapshot(t,STEP,btc,coins,oldest,len(gate_markets),iso);tl[t]=z
            if i%12==0 or i==len(times):patch(done=i)
        states,gates=gate_series(tl,start,cut,iso)
        # C gate audit using identical native open proxy as V0.4.1.
        for g in gates:
            t,e=g["entry_ts"],g["exit_ts"]
            if e<cut and t in btc and e in btc and all(k in btc for k in range(t,e,STEP)):
                g["btc_net_pct"]=net(btc[e][1],btc[t][1])
        patch(phase="3/3 기존 종목 조건 검증 (80종목)",done=0,total=len(sample))
        rows=[]
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs={pool.submit(candidates,m,coins[m],start,cut,states,da,ctx):m for m in sample if m in coins}
            absent=len(sample)-len(jobs);patch(done=absent)
            for f in as_completed(jobs):
                m=jobs[f]
                try:rr,q=f.result();rows.extend(rr);coverage.append(q)
                except Exception as e:errors.append(dict(record_type="error",market=m,phase="candidate",error=str(e)))
                with LOCK:STATE["done"]+=1;STATE["error_count"]=len(errors)
        summary=summary_rows(rows);rows.sort(key=lambda r:(r["ts"],r["market"],r["strategy"]))
        windows=[tl[t] for t in range(start,cut,STEP)]
        settings=dict(record_type="settings",version=VERSION,days=days,mode=mode,period_start=iso(start),data_end=iso(cut),gate_universe=len(gate_markets),
            candidate_universe=len(sample),usable_windows=sum(r["usable"] for r in windows),total_windows=len(windows),gate_hours=sum(g["hours"] for g in gates),gate_count=len(gates),
            notes="C same V0.4.1; candidates at 4h boundaries only; D bottom preset; T415 native 1h confirmation; whale 6/6 + 7d spike filter; live quote drift not replayable; intraday daily high from completed 1h; same fixed horizons; no portfolio; current listings only; fee roundtrip .08%; no slippage")
        allrows=[settings]+summary+gates+rows+list(tl.values())+coverage+errors
        fields=list(dict.fromkeys(k for r in allrows for k in r));buf=io.StringIO();w=csv.DictWriter(buf,fieldnames=fields);w.writeheader();w.writerows(allrows)
        name="BITHUMB_MARKET_CYCLE_V0_5_"+str(days)+"D_"+mode.upper()+"_"+now().astimezone(ctx["KST"]).strftime("%Y%m%d%H%M")+".csv"
        patch(status="done",phase="완료",summary=summary,gates=gates,settings=settings,errors=errors,error_count=len(errors),csv_bytes=("\ufeff"+buf.getvalue()).encode(),csv_name=name,elapsed_seconds=round(time.monotonic()-begin,1))
    except Exception as e:patch(status="error",phase="실패",errors=[dict(error=str(e))],error_count=1)
def start(ctx,days,mode):
    with LOCK:
        if STATE["status"]=="running":return False
        STATE.clear();STATE.update(status="running",phase="준비",done=0,total=0,summary=[],gates=[],errors=[],error_count=0,scan_id=str(time.time_ns()))
    threading.Thread(target=run,args=(ctx,days,mode),daemon=True).start();return True
HTML=r"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BITHUMB MARKET CYCLE V0.5</title><style>
*{box-sizing:border-box}[hidden]{display:none!important}body{max-width:900px;margin:auto;padding:14px;background:#f5f8f7;color:#172a23;font:14px/1.6 system-ui}section{background:white;border:1px solid #d7e3dd;border-radius:12px;margin:12px 0;padding:14px}h1{font-size:23px}h2{font-size:17px}small{display:block;color:#53645d}button,a,select{font:inherit;border:1px solid #a8bfb3;border-radius:8px;padding:10px;background:white;color:#176345;text-decoration:none;display:inline-block;margin:4px 0}button{background:#176345;color:white;width:100%}button:disabled{opacity:.5}progress{width:100%}pre{white-space:pre-wrap;color:#b33b39}.scroll{overflow:auto}table{border-collapse:collapse;white-space:nowrap;width:100%;font-size:12px}td,th{padding:7px;border-bottom:1px solid #ddd;text-align:right}td:first-child,th:first-child{text-align:left}</style>
<h1>BITHUMB MARKET CYCLE V0.5</h1><small>C형 시장 필터 × 기존 종목 검색식 비교 연구 · 실제 주문 없음</small><a href="/live29">← 통합 LIVE</a> <a href="/marketcycle04">V0.4.1 시장 연구</a>
<section><label>기간 <select id="days"><option value="30">30일</option><option value="90">90일</option></select></label> <label>시장 판단 <select id="mode"><option value="sample">80종목</option><option value="all">전체 KRW 알트</option></select></label><button id="go">시장 필터 결합 검증 시작</button><p id="phase">대기</p><progress id="bar" max="1" value="0"></progress><p id="info"></p><pre id="errors"></pre><details><summary>연구 기준</summary><small>C형 기존 진입·종료 유지. 종목 검색은 양쪽 모두 같은 80종목, 4시간 경계에서만 평가. 저점형 D의 BUY/WATCH 분리, 단타 T415 BUY, 매집 V2.1의 6/6 및 최근 7거래일 일중 30% 급등 제외. 현재 일봉은 완료 1시간봉으로 재구성; 누락 시 미확인. 실제 실시간 조회가 대비 추격 조건은 과거 재현 불가. 신규 상장 14일 이전 데이터 확인, 현재 상장 종목만 포함. 종목·방식별 24h 중복 제거(매집 9일). C 구간 내/외/미확인 비교, 같은 신호 집합에서 분류. 다음 4시간봉 시가 기준 4/12/24h 종가 수익률, 왕복 0.08%, 슬리피지 0. 개별 전략의 실제 분할익절·손절·보유기간을 적용한 백테스트 아님. 시장 종료 시 청산하지 않는 고정 기간 비교 연구. 누락 결과 제외 및 건수 표시. 시장 전체 모의계좌 수익률 아님.</small></details></section>
<section><h2>C형 시장 구간</h2><p id="gateinfo"></p><div class="scroll"><table id="gates"></table></div></section>
<section><h2>종목별 시장 필터 효과</h2><label>평가 시간 <select id="h"><option value="4">4시간</option><option value="12">12시간</option><option value="24" selected>24시간</option></select></label><div class="scroll"><table id="summary"></table></div><a id="csv" hidden>전체 CSV 받기</a></section>
<script>
const $=x=>document.getElementById(x),names={BOTTOM_BUY:'저점 D BUY',BOTTOM_WATCH:'저점 D WATCH',SCALP_BUY:'단타 BUY',WHALE_STRONG:'매집 STRONG WATCH'},groups={ALL:'전체',IN:'C 구간 안',OUT:'C 구간 밖',UNKNOWN:'시장 미확인'};let summary=[],loaded=null,busy=false,starting=false;
const f=v=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(2):'—';
function table(id,heads,rows){let h=$(id);h.replaceChildren();for(let [i,r] of [heads,...rows].entries()){let tr=document.createElement('tr');for(let v of r){let c=document.createElement(i?'td':'th');c.textContent=v??'—';tr.append(c)}h.append(tr)}}
function draw(){table('summary',['전략','시장','신호','유효','종목','C구간 수','평균 순%','중앙 순%','양수 비율%','최저 중앙%','최악%'],summary.filter(r=>r.horizon_hours===Number($('h').value)).map(r=>[names[r.strategy],groups[r.gate_state],r.signals,r.valid,r.unique_markets,r.gate_episodes,f(r.mean_net),f(r.median_net),f(r.win_pct),f(r.median_low),f(r.worst_low)]))}
$('h').onchange=draw;
async function poll(){if(busy||starting)return;busy=true;try{let r=await fetch('/marketcycle05/status',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);let s=await r.json();$('go').disabled=$('days').disabled=$('mode').disabled=s.status==='running';$('phase').textContent=s.phase+' '+s.done+'/'+s.total;$('bar').max=Math.max(1,s.total);$('bar').value=s.done;$('info').textContent=s.universe?'시장 '+s.universe+' · 종목 '+s.candidate_universe+' · 오류 '+(s.error_count||0)+' · '+(s.elapsed_seconds??'—')+'초':'';$('errors').textContent=(s.error_preview||[]).map(e=>(e.market||'')+' '+e.error).join('\n');if(s.status==='done'&&loaded!==s.scan_id){let rr=await fetch('/marketcycle05/results',{cache:'no-store'});if(!rr.ok)throw Error('결과 HTTP '+rr.status);let d=await rr.json();if(d.scan_id!==s.scan_id)return;summary=d.summary;draw();let z=d.settings;$('gateinfo').textContent='시장 유효 '+z.usable_windows+'/'+z.total_windows+' · C구간 '+z.gate_count+'건 · '+z.gate_hours+'시간';table('gates',['진입','종료','시간','이유','BTC 순%'],d.gates.map(g=>[g.entry_time,g.exit_time,g.hours,g.exit_reason,f(g.btc_net_pct)]));loaded=s.scan_id;$('csv').href='/marketcycle05/csv?scan_id='+encodeURIComponent(loaded);$('csv').hidden=false}}catch(e){$('phase').textContent='연결 오류: '+e.message}finally{busy=false}}
$('go').onclick=async()=>{if(starting||busy)return;starting=true;$('go').disabled=true;try{let r=await fetch('/marketcycle05/start?mode='+$('mode').value+'&days='+$('days').value,{method:'POST'});if(!r.ok||!(await r.json()).started)throw Error('검색 실행 중');loaded=null;$('csv').hidden=true;$('gates').replaceChildren();$('summary').replaceChildren()}catch(e){$('phase').textContent=e.message}finally{starting=false;poll()}};poll();setInterval(poll,2000);
</script></html>"""
def handle(h,u,ctx,post=False):
    p=u.path
    if not(p=="/marketcycle05" or p.startswith("/marketcycle05/")):return False
    q=parse_qs(u.query)
    if post and p=="/marketcycle05/start":
        mode=q.get("mode",["sample"])[0];days=q.get("days",["30"])[0]
        if mode not in ("all","sample") or days not in ("30","90"):h.js({"error":"invalid options"},400)
        else:h.js({"started":start(ctx,int(days),mode)})
    elif not post and p=="/marketcycle05":h.send(HTML,"text/html; charset=utf-8")
    elif not post and p=="/marketcycle05/status":
        with LOCK:
            d={k:v for k,v in STATE.items() if k not in ("summary","gates","settings","errors","csv_bytes")};d["error_preview"]=STATE["errors"][:8]
        h.js(d)
    elif not post and p=="/marketcycle05/results":
        with LOCK:d=dict(scan_id=STATE.get("scan_id"),summary=STATE["summary"],gates=STATE["gates"],settings=STATE.get("settings",{}))
        h.js(d)
    elif not post and p=="/marketcycle05/csv":
        with LOCK:
            ok=STATE["status"]=="done" and q.get("scan_id",[""])[0]==STATE.get("scan_id");b=STATE.get("csv_bytes");name=STATE.get("csv_name")
        if not ok or not b:h.js({"error":"scan again"},409)
        else:h.send(b,"text/csv; charset=utf-8",filename=name)
    else:h.js({"error":"not found"},404)
    return True
