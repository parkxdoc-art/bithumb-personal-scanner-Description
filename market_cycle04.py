"""Market cycle V0.4.1: native 4h causal entry/exit research, no orders."""
import csv,io,math,statistics,threading,time
from concurrent.futures import ThreadPoolExecutor,as_completed
from urllib.parse import parse_qs
VERSION="BITHUMB MARKET CYCLE V0.4.1"
DAY=86400;HOUR=3600;FEE=.0004
LOCK=threading.Lock()
STATE=dict(status="idle",phase="대기",done=0,total=0,summary=[],trades=[],coverage=[],errors=[])
LABELS={"C":"기존 C 기준","D":"회복 증가 조기 진입","E":"기존 C + 조기 종료","F":"조기 진입 + 조기 종료"}
def patch(**kw):
    with LOCK:STATE.update(kw)
def pct(a,b):return 100*(a/b-1) if b>0 else None
def net(a,b):return 100*(a*(1-FEE)/(b*(1+FEE))-1)
def med(a):return statistics.median(a) if a else None
def validmap(rows,ctx):return {r[0]:r for r in rows if ctx["r131valid"](r)}
def collect(m,unit,cut,earliest,ctx,repair_limit=2):
    step=unit*60;pages=math.ceil((cut-earliest)/step/200)
    by=validmap(ctx["candles"](m,unit,cut,200,pages=pages),ctx)
    missing_before=0;missing_after=0;repairs=0;repair_errors=[]
    if by:
        # Only repair inside the observed listing history; no invented candles.
        lo=max(earliest,min(by));lo=cut-((cut-lo)//step)*step
        missing=[t for t in range(lo,cut,step) if t not in by]
        missing_before=len(missing)
        # Re-fetch windows ending after the newest missing interval, at most two per market/TF.
        pending=set(missing)
        for _ in range(repair_limit):
            if not pending:break
            t=max(pending);end=min(cut,t+step)
            try:
                fixed=validmap(ctx["candles"](m,unit,end,200,latest=False),ctx)
                by.update({k:r for k,r in fixed.items() if k<cut and (cut-k)%step==0})
                repairs+=1
            except Exception as e:repair_errors.append(str(e))
            pending={k for k in pending if k<end-200*step}
        missing_after=sum(t not in by for t in range(lo,cut,step))
    return by,dict(bars=len(by),oldest_ts=min(by,default=None),missing_before=missing_before,missing_after=missing_after,
                   repaired=max(0,missing_before-missing_after),repair_requests=repairs,repair_errors=" | ".join(repair_errors))
def view(by,t,step):
    n=DAY//step
    # Core needs exactly 6 consecutive completed bars for current/previous MA5.
    rs=[by.get(k) for k in range(t-6*step,t,step)]
    if any(r is None for r in rs):return None
    last=rs[-1];p=last[4];prev=rs[-2][4]
    ma=statistics.fmean(r[4] for r in rs[-5:]);mp=statistics.fmean(r[4] for r in rs[-6:-1])
    prev24=by.get(t-(n+1)*step)
    old=[by.get(k) for k in range(t-(n+1)*step,t-step,step)]
    q1=[by.get(k) for k in range(t-n*step,t,step)]
    q0=[by.get(k) for k in range(t-2*n*step,t-n*step,step)]
    q_ok=all(r is not None for r in q1+q0)
    range_ok=all(r is not None for r in old)
    return (pct(p,prev),pct(p,prev24[4]) if prev24 else None,p>ma,p>ma and prev<=mp,p<ma and prev>=mp,
            last[2]>max(r[2] for r in old) if range_ok else None,last[3]<min(r[3] for r in old) if range_ok else None,
            sum(r[6] for r in q1) if q_ok else None,sum(r[6] for r in q0) if q_ok else None,p)
def snapshot(t,step,btc,coins,oldest,universe,iso):
    b=view(btc,t,step)
    eligible=0;rs=[];members=[]
    for m,by in coins.items():
        if oldest[m]+step>t-14*DAY:continue
        eligible+=1
        v=view(by,t,step)
        if v is not None:rs.append(v);members.append(m)
    n=len(rs);z=dict(record_type="timeline",unit_minutes=step//60,ts=t,time=iso(t),eligible=eligible,valid=n,
        coverage_pct=100*n/eligible if eligible else None,usable=bool(b and n>=max(1,math.ceil(.8*eligible),math.ceil(.6*universe))))
    if b:z.update(btc_ret_bar=b[0],btc_ret24=b[1],btc_above_ma5=b[2],btc_price=b[9])
    if n:
        rets=[r[1] for r in rs if r[1] is not None]
        ranges=[r for r in rs if r[5] is not None and r[6] is not None]
        turnover=[r for r in rs if r[7] is not None and r[8] is not None]
        q=sum(r[7] for r in turnover);q0=sum(r[8] for r in turnover)
        z.update(up_bar_pct=100*sum(r[0]>0 for r in rs)/n,above_ma5_pct=100*sum(r[2] for r in rs)/n,
            cross_up_pct=100*sum(r[3] for r in rs)/n,cross_down_pct=100*sum(r[4] for r in rs)/n,
            ret24_valid=len(rets),range24_valid=len(ranges),turnover48_valid=len(turnover),
            up24_pct=100*sum(v>0 for v in rets)/len(rets) if rets else None,median_alt_ret24=med(rets),
            new_high_pct=100*sum(r[5] for r in ranges)/len(ranges) if ranges else None,
            new_low_pct=100*sum(r[6] for r in ranges)/len(ranges) if ranges else None,
            turnover24_krw=q if turnover else None,turnover24_change_pct=pct(q,q0) if turnover else None,
            strong_vs_btc_pct=100*sum(v>b[1] for v in rets)/len(rets) if b and b[1] is not None and rets else None)
    return z,members
def flags(z):
    if not z or not z["usable"]:return False,False,False
    a=z["up_bar_pct"]>=70 and z["btc_ret_bar"]>0
    b=a and z["above_ma5_pct"]>=70
    sustain=z["up_bar_pct"]>=60 and z["above_ma5_pct"]>=60 and z["btc_ret_bar"]>0
    return a,b,sustain
def basket_result(coins,members,btc,t,e,step):
    # Entry cohort chosen solely by completed snapshots; missing later observations never silently dropped.
    bp=btc.get(t);be=btc.get(e)
    if not bp or not be:return dict(status="missing_btc")
    btc_path=[btc.get(k) for k in range(t,e,step)]
    if any(r is None for r in btc_path):return dict(status="missing_btc")
    ret=net(be[1],bp[1]);low=min(0.,net(min(r[3] for r in btc_path),bp[1]),ret)
    z=dict(status="ok",btc_net_pct=ret,btc_low_pct=low,btc_gross_pct=pct(be[1],bp[1]),basket_members=len(members))
    # Fixed equal-weight buy-and-hold price proxy, no rebalancing and no ex-post survivor substitution.
    complete=[];missing=0
    for m in members:
        by=coins[m];a=by.get(t);b=by.get(e)
        path=[by.get(k) for k in range(t,e,step)]
        if not a or not b or any(r is None for r in path):missing+=1;continue
        complete.append((a[1],b[1],path))
    z.update(basket_missing=missing,basket_complete=len(complete),basket_usable=bool(members and not missing))
    # No basket performance claim when any originally selected member has incomplete prices.
    if z["basket_usable"]:
        ends=[net(b,a) for a,b,_ in complete]
        vals=[statistics.fmean(net(path[i][4],a) for a,b,path in complete) for i in range((e-t)//step)]
        gross=[pct(b,a) for a,b,_ in complete]
        z.update(basket_net_pct=statistics.fmean(ends),basket_gross_pct=statistics.fmean(gross),
            basket_low_close_pct=min([0.,statistics.fmean(ends)]+vals),basket_up_pct=100*sum(v>0 for v in ends)/len(ends))
    return z
def replay(tl,member,coins,btc,step,start,cut,iso):
    trades=[];events=[];n=DAY//step
    for t in range(start,cut,step):
        z=tl.get(t);a,b,s=flags(z)
        # Last 24h includes only prior completed snapshots, not current or future.
        weak=any(tl.get(k,{}).get("usable") and tl[k]["above_ma5_pct"]<=30 for k in range(t-DAY,t,step))
        pa,pb,ps=flags(tl.get(t-step))
        # One more closed bar with broad participation; prior weakness in last 24h plus preceding bar.
        prior=tl.get(t-step)
        # Earlier alternative: broad recovery with improving participation.
        early=bool(weak and b and prior and prior["usable"] and
            z["up_bar_pct"]-prior["up_bar_pct"]>=10 and z["above_ma5_pct"]-prior["above_ma5_pct"]>=10)
        original=weak and pb and s
        sig={"C":original,"D":early,"E":original,"F":early}
        for method,ok in sig.items():
            if ok:events.append(dict(record_type="signal",unit_minutes=step//60,method=method,ts=t,time=iso(t),up_bar_pct=z["up_bar_pct"],above_ma5_pct=z["above_ma5_pct"],btc_ret_bar=z["btc_ret_bar"]))
        z.update(weak_prior24=weak)
        z.update({"signal_"+method:ok for method,ok in sig.items()})
    for method in LABELS:
        hold=None;members=[];entry_z=None;seq=0
        for t in range(start,cut+1,step):
            z=tl.get(t)
            if hold is not None:
                why=None
                if t-hold>=2*DAY:why="TIME48H"
                elif not z or not z["usable"]:why="DATA_GAP"
                elif z["above_ma5_pct"]<50 or (z["up_bar_pct"]<35 and z["btc_ret_bar"]<0):why="WEAKNESS"
                elif method in ("E","F"):
                    prev=tl.get(t-step)
                    if prev and prev["usable"] and (
                        (z["up_bar_pct"]<50 and z["above_ma5_pct"]<prev["above_ma5_pct"] and z["btc_ret_bar"]<0)
                        or (prev["above_ma5_pct"]-z["above_ma5_pct"]>=15 and z["cross_down_pct"]>=15)):
                        why="EARLY_WEAKNESS"
                if why is None and t==cut:why="RIGHT_CENSORED"
                if why:
                    row=dict(record_type="trade",unit_minutes=step//60,method=method,trade_id=seq,
                        entry_ts=hold,entry_time=iso(hold),exit_ts=t,exit_time=iso(t),hours=(t-hold)//HOUR,exit_reason=why,
                        entry_up_pct=entry_z["up_bar_pct"],entry_ma_pct=entry_z["above_ma5_pct"],entry_btc_ret=entry_z["btc_ret_bar"],exit_up_pct=z.get("up_bar_pct") if z else None,exit_ma_pct=z.get("above_ma5_pct") if z else None)
                    if why=="RIGHT_CENSORED" or t>=cut:
                        row.update(status="censored")
                    else:row.update(basket_result(coins,members,btc,hold,t,step))
                    trades.append(row);hold=None
                    # No immediate same-boundary reentry.
                    continue
            if hold is None and t<cut and z and z.get("signal_"+method):
                hold=t;members=member[t];entry_z=z;seq+=1
    return trades,events
def summarize(trades,events,days):
    out=[]
    for unit in (240,):
        for method,label in LABELS.items():
            es=[r for r in events if r["unit_minutes"]==unit and r["method"]==method]
            ts=[r for r in trades if r["unit_minutes"]==unit and r["method"]==method]
            ok=[r for r in ts if r["status"]=="ok"];basket=[r for r in ok if r.get("basket_usable")]
            vals=[r["btc_net_pct"] for r in ok];av=[r["basket_net_pct"] for r in basket]
            wealth=1
            for v in vals:wealth*=1+v/100
            z=dict(record_type="summary",unit_minutes=unit,method=method,label=label,days=days,raw_signals=len(es),entries=len(ts),btc_valid=len(ok),basket_valid=len(basket),
                censored=sum(r["status"]=="censored" for r in ts),missing_btc=sum(r["status"]=="missing_btc" for r in ts),basket_incomplete=len(ok)-len(basket),
                exposure_hours=sum(r["hours"] for r in ok),exposure_pct=100*sum(r["hours"] for r in ok)/(days*24),median_hours=med([r["hours"] for r in ok]),btc_win_pct=100*sum(v>0 for v in vals)/len(vals) if vals else None,
                btc_median_net=med(vals),btc_compound_pct=100*(wealth-1) if vals else None,btc_worst_low= min((r["btc_low_pct"] for r in ok),default=None),
                basket_median_net=med(av),basket_win_pct=100*sum(v>0 for v in av)/len(av) if av else None,basket_worst_close=min((r["basket_low_close_pct"] for r in basket),default=None))
            out.append(z)
    return out
def run(ctx,mode,days):
    begin=time.monotonic()
    try:
        now=ctx["now"];candles=ctx["candles"];iso=ctx["iso"];end=int(now().timestamp())
        p4=candles("KRW-BTC",240,end,8,latest=True)
        if len(p4)<2:raise ValueError("BTC 4시간봉 경계 확인 실패")
        anchor4=p4[-1][0]%(4*HOUR)
        cut=(end-anchor4)//(4*HOUR)*(4*HOUR)+anchor4
        if not any(r[0]==cut-4*HOUR and ctx["r131valid"](r) for r in p4):raise ValueError("BTC 마지막 완료 4시간봉 부족")
        start=cut-days*DAY;earliest=start-16*DAY-4*HOUR
        pages=math.ceil((cut-earliest)/(4*HOUR)/200)
        universe=sorted({x["market"] for x in ctx["api"]("market/all") if x["market"].startswith("KRW-") and x["market"][4:] not in ctx["STABLE"] and x["market"]!="KRW-BTC"})
        total=len(universe)
        if mode=="sample" and total>80:universe=[universe[i*total//80] for i in range(80)]
        if not universe:raise ValueError("시장 목록 없음")
        patch(phase="4시간봉 원본 수집",total=len(universe),universe=len(universe),total_universe=total,mode=mode,days=days,pages=pages,period_start=iso(start),data_end=iso(cut))
        trades=[];events=[];timeline=[];coverage=[];errors=[]
        for step in (4*HOUR,):
            unit=step//60
            # Same research boundaries, native candles at each resolution.
            earliest=start-16*DAY-step
            bc,bcov=collect("KRW-BTC",unit,cut,earliest,ctx,repair_limit=3)
            coverage.append(dict(record_type="coverage",unit_minutes=unit,market="KRW-BTC",status="ok" if bc else "missing",**bcov))
            if not bc or cut-step not in bc:raise ValueError("BTC "+str(unit)+"분봉 마지막 완료봉 부족")
            coins={};oldest={}
            patch(phase=str(unit)+"분 원본 수집 및 누락 재확인",done=0,total=len(universe),pages=math.ceil((cut-earliest)/step/200))
            def fetch(m):return collect(m,unit,cut,earliest,ctx)
            with ThreadPoolExecutor(max_workers=4) as pool:
                jobs={pool.submit(fetch,m):m for m in universe}
                for f in as_completed(jobs):
                    m=jobs[f]
                    try:
                        by,a=f.result()
                        if by:coins[m]=by;oldest[m]=min(by)
                        coverage.append(dict(record_type="coverage",unit_minutes=unit,market=m,status="ok" if by else "missing",**a))
                    except Exception as e:
                        errors.append(dict(record_type="error",unit_minutes=unit,market=m,error=str(e)))
                        coverage.append(dict(record_type="coverage",unit_minutes=unit,market=m,status="error"))
                    with LOCK:STATE["done"]+=1;STATE["error_count"]=len(errors)
            times=range(start-DAY,cut+1,step);tl={};member={}
            patch(phase=str(unit)+"분봉 시장 폭 계산",done=0,total=len(times))
            for i,t in enumerate(times,1):
                z,ms=snapshot(t,step,bc,coins,oldest,len(universe),iso);tl[t]=z;member[t]=ms
                if i%12==0 or i==len(times):patch(done=i)
            patch(phase=str(unit)+"분봉 진입·종료 리플레이")
            tr,ev=replay(tl,member,coins,bc,step,start,cut,iso)
            trades.extend(tr);events.extend(ev);timeline.extend(tl.values())
            del coins,member,bc,tl
        summary=summarize(trades,events,days)
        settings=dict(record_type="settings",version=VERSION,mode=mode,days=days,period_start=iso(start),data_end=iso(cut),universe=len(universe),total_universe=total,fee_per_side_pct=.04,
            max_hold_hours=48,weak_prior_ma_pct=30,entry_up_pct=70,entry_ma_pct=70,persist_up_pct=60,persist_ma_pct=60,exit_ma_pct=50,exit_up_pct=35,
            notes="native 4h only; C identical to V0.3; D earlier recovery +10pp both breadth measures; E/F early exit; core 6 bars; bounded gap refetch; no synthetic bars; next open proxy; current listings only; >=14d observed history; strict basket; no slippage; censored exits excluded")
        quality=[]
        for unit in (240,):
            rr=[r for r in timeline if r["unit_minutes"]==unit and r["ts"]>=start]
            cv=[r for r in coverage if r["unit_minutes"]==unit]
            quality.append(dict(record_type="quality",unit_minutes=unit,windows=len(rr),usable_windows=sum(r["usable"] for r in rr),
                median_coverage_pct=med([r["coverage_pct"] for r in rr if r["coverage_pct"] is not None]),
                missing_before=sum(r.get("missing_before",0) for r in cv),missing_after=sum(r.get("missing_after",0) for r in cv),
                repaired=sum(r.get("repaired",0) for r in cv),repair_requests=sum(r.get("repair_requests",0) for r in cv),
                ret24_median_valid=med([r.get("ret24_valid",0) for r in rr]),range24_median_valid=med([r.get("range24_valid",0) for r in rr]),
                turnover48_median_valid=med([r.get("turnover48_valid",0) for r in rr])))
        # Calendar-month attribution by entry time, not a separately reset replay.
        months=sorted({iso(t)[:7] for t in range(start,cut,4*HOUR)})
        monthly=[]
        for month in months:
            for method,label in LABELS.items():
                tt=[r for r in trades if r["method"]==method and r["entry_time"][:7]==month]
                ok=[r for r in tt if r["status"]=="ok"]
                vv=[r["btc_net_pct"] for r in ok]
                wealth=math.prod(1+v/100 for v in vv)
                monthly.append(dict(record_type="monthly",month=month,method=method,label=label,entries=len(tt),btc_valid=len(ok),
                    exposure_hours=sum(r["hours"] for r in ok),btc_compound_pct=100*(wealth-1) if vv else None,
                    btc_win_pct=100*sum(v>0 for v in vv)/len(vv) if vv else None))
        rows=[settings]+quality+summary+monthly+trades+events+timeline+coverage+errors
        fields=list(dict.fromkeys(k for r in rows for k in r));b=io.StringIO();w=csv.DictWriter(b,fieldnames=fields);w.writeheader();w.writerows(rows)
        name="BITHUMB_MARKET_CYCLE_V0_4_1_"+str(days)+"D_"+mode.upper()+"_"+now().astimezone(ctx["KST"]).strftime("%Y%m%d%H%M")+".csv"
        patch(status="done",phase="완료",summary=summary,quality=quality,monthly=monthly,trades=trades,coverage=coverage,errors=errors,error_count=len(errors),csv_bytes=("\ufeff"+b.getvalue()).encode(),csv_name=name,elapsed_seconds=round(time.monotonic()-begin,1))
    except Exception as e:patch(status="error",phase="실패",errors=[dict(error=str(e))],error_count=1)
def start(ctx,mode,days):
    with LOCK:
        if STATE["status"]=="running":return False
        STATE.clear();STATE.update(status="running",phase="준비",done=0,total=0,summary=[],trades=[],coverage=[],errors=[],error_count=0,scan_id=str(time.time_ns()))
    threading.Thread(target=run,args=(ctx,mode,days),daemon=True).start();return True
HTML=r"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BITHUMB MARKET CYCLE V0.4.1</title><style>
*{box-sizing:border-box}[hidden]{display:none!important}body{max-width:880px;margin:auto;padding:14px;background:#f5f8f7;color:#172a23;font:14px/1.6 system-ui}section{background:white;border:1px solid #d7e3dd;border-radius:12px;margin:12px 0;padding:14px}h1{font-size:23px}h2{font-size:17px}small{display:block;color:#53645d}button,a,select{font:inherit;border:1px solid #a8bfb3;border-radius:8px;padding:10px;background:white;color:#176345;text-decoration:none;display:inline-block;margin:4px 0}button{background:#176345;color:white;width:100%}button:disabled{opacity:.5}progress{width:100%}pre{white-space:pre-wrap;color:#b33b39}.scroll{overflow:auto}table{border-collapse:collapse;white-space:nowrap;width:100%;font-size:12px}td,th{padding:7px;border-bottom:1px solid #ddd;text-align:right}td:first-child,th:first-child{text-align:left}</style>
<h1>BITHUMB MARKET CYCLE V0.4.1</h1><small>시장 진입·종료 리플레이 · 4시간봉 전용 · 실제 주문 없음</small><a href="/live29">← 통합 LIVE</a> <a href="/marketcycle03">V0.3 비교 연구</a>
<section><label>기간 <select id="days"><option value="30">30일</option><option value="90">90일</option><option value="180">180일</option><option value="365">365일</option></select></label> <label>대상 <select id="mode"><option value="sample">80종목</option><option value="all">전체 KRW 알트</option></select></label><button id="go">시장 진입·종료 검증 시작</button><p id="estimate"></p><p id="phase">대기</p><progress id="bar" max="1" value="0"></progress><p id="info"></p><pre id="errors"></pre><details><summary>연구 기준</summary><small>4시간봉 원본만 수집. V0.3과 동일한 핵심 6봉 및 시장 유효율(적격 80%, 선택 종목 60%). BTC·스테이블 제외, 14일 이전 완료봉 확인. 직전 24시간 MA5 위 종목 30% 이하 관측 필요. C: 직전 봉 상승 종목·MA5 위 종목 각각 70% 이상, 현재 봉 각각 60% 이상, 두 봉 모두 BTC 상승. D: 현재 봉 두 비율 각각 70% 이상 및 직전 대비 각각 10%p 이상 증가, BTC 상승. E는 C 진입, F는 D 진입에 조기 종료 적용. 기본 종료: MA5 위 50% 미만 또는 상승 종목 35% 미만과 BTC 하락, 데이터 부족, 최대 48h. 조기 종료: 상승 종목 50% 미만·MA5 위 비율 감소·BTC 하락 동시 발생 또는 MA5 위 비율 15%p 이상 감소·하향 돌파 15% 이상. 완료봉 신호 다음 봉 시가 프록시. 왕복 0.08%, 슬리피지 0. 같은 시점 재진입 없음. 미청산 제외. 알트 동일 비중 바스켓은 모든 구성 종목 가격 확보 시만 계산. 현재 상장 종목만 조사하므로 생존 편향 가능. 모두 잠정 연구 조건.</small></details></section>
<section><h2>데이터 품질</h2><div class="scroll"><table id="quality"></table></div><small>연구기간 기준 핵심 유효 시점, 유효율 및 원본 누락 복구. 참고 지표의 분모는 CSV에 별도 기록.</small></section><section><h2>전략별 비교</h2><div class="scroll"><table id="summary"></table></div><small>BTC 복리: 유효 종료 사례만 순차 곱, 미확인·미청산 제외. 알트 최저는 동시 종가 기준이며 장중 최저 아님. 전체 CSV에는 모든 진입·종료와 시장 지표 포함.</small><a id="csv" hidden>전체 CSV 받기</a></section><section><h2>월별 비교</h2><small>진입 월 기준으로 종료 성과 귀속. 월 경계를 넘긴 거래 포함. 월별 독립 재시작 아님.</small><div class="scroll"><table id="monthly"></table></div></section><section><h2>진입·종료 사례</h2><label>방식 <select id="method"><option>C</option><option>D</option><option>E</option><option>F</option></select></label><div class="scroll"><table id="trades"></table></div></section>
<script>
const $=x=>document.getElementById(x);let data=[],loaded=null,busy=false,starting=false;
const f=v=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(2):'—';
function table(id,heads,rows){let h=$(id);h.replaceChildren();for(let [i,r] of [heads,...rows].entries()){let tr=document.createElement('tr');for(let v of r){let c=document.createElement(i?'td':'th');c.textContent=v??'—';tr.append(c)}h.append(tr)}}
function draw(){table('trades',['진입','종료','시간','종료 이유','BTC 순%','BTC 최저%','알트 순%','알트 최저 종가%','상태'],data.filter(r=>r.method===$('method').value).map(r=>[r.entry_time,r.exit_time,r.hours,r.exit_reason,f(r.btc_net_pct),f(r.btc_low_pct),f(r.basket_net_pct),f(r.basket_low_close_pct),r.status+(r.basket_usable===false?' / 알트 미확인':'')]))}
$('method').onchange=draw;
function estimate(){let days=Number($('days').value);$('mode').options[1].disabled=days>90;if(days>90&&$('mode').value==='all')$('mode').value='sample';let n=Math.ceil((days+16.2)*6/200);$('estimate').textContent='4h 기본 '+n+'페이지 + 제한적 재수집 · 180/365일은 80종목만 지원';}
$('days').onchange=$('mode').onchange=estimate;estimate();
async function poll(){if(busy||starting)return;busy=true;try{let r=await fetch('/marketcycle04/status',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);let s=await r.json();$('go').disabled=$('days').disabled=$('mode').disabled=s.status==='running';$('phase').textContent=s.phase+' '+s.done+'/'+s.total;$('bar').max=Math.max(1,s.total);$('bar').value=s.done;$('info').textContent=s.universe?'대상 '+s.universe+'/'+s.total_universe+' · 페이지 '+s.pages+' · 오류 '+(s.error_count||0)+' · '+(s.elapsed_seconds??'—')+'초':'';$('errors').textContent=(s.error_preview||[]).map(e=>(e.market||'')+' '+e.error).join('\n');if(s.status==='done'&&loaded!==s.scan_id){let rr=await fetch('/marketcycle04/results',{cache:'no-store'});if(!rr.ok)throw Error('결과 HTTP '+rr.status);let d=await rr.json();if(d.scan_id!==s.scan_id)return;loaded=s.scan_id;data=d.trades;table('quality',['시간봉','유효/전체 시점','유효율 중앙%','누락 전','누락 후','복구','재요청','24h 수익률 유효 중앙','신고저가 유효 중앙','거래대금 유효 중앙'],d.quality.map(x=>[x.unit_minutes+'분',x.usable_windows+'/'+x.windows,f(x.median_coverage_pct),x.missing_before,x.missing_after,x.repaired,x.repair_requests,f(x.ret24_median_valid),f(x.range24_median_valid),f(x.turnover48_median_valid)]));table('summary',['시간봉','방식','신호','진입','BTC 유효','알트 유효','보유 중앙h','참여 시간%','BTC 승률%','BTC 중앙%','BTC 복리%','BTC 최저%','알트 중앙%','알트 승률%'],d.summary.map(x=>[x.unit_minutes+'분',x.method+' '+x.label,x.raw_signals,x.entries,x.btc_valid,x.basket_valid,f(x.median_hours),f(x.exposure_pct),f(x.btc_win_pct),f(x.btc_median_net),f(x.btc_compound_pct),f(x.btc_worst_low),f(x.basket_median_net),f(x.basket_win_pct)]));table('monthly',['월','방식','진입','유효','참여 시간h','BTC 복리%','BTC 승률%'],d.monthly.map(x=>[x.month,x.method,x.entries,x.btc_valid,x.exposure_hours,f(x.btc_compound_pct),f(x.btc_win_pct)]));draw();$('csv').href='/marketcycle04/csv?scan_id='+encodeURIComponent(loaded);$('csv').hidden=false}}catch(e){$('phase').textContent='연결 오류: '+e.message}finally{busy=false}}
$('go').onclick=async()=>{if(starting||busy)return;starting=true;$('go').disabled=true;try{let r=await fetch('/marketcycle04/start?mode='+$('mode').value+'&days='+$('days').value,{method:'POST'});if(!r.ok||!(await r.json()).started)throw Error('검색 실행 중');loaded=null;$('csv').hidden=true;$('trades').replaceChildren();$('summary').replaceChildren();$('quality').replaceChildren();$('monthly').replaceChildren()}catch(e){$('phase').textContent=e.message}finally{starting=false;poll()}};poll();setInterval(poll,2000);
</script></html>"""
def handle(h,u,ctx,post=False):
    p=u.path
    if not(p=="/marketcycle04" or p.startswith("/marketcycle04/")):return False
    q=parse_qs(u.query)
    if post and p=="/marketcycle04/start":
        mode=q.get("mode",["sample"])[0];days=q.get("days",["30"])[0]
        if mode not in ("all","sample") or days not in ("30","90","180","365") or (mode=="all" and days not in ("30","90")):h.js({"error":"30/90일 전체 또는 30/90/180/365일 80종목만 지원"},400)
        else:h.js({"started":start(ctx,mode,int(days))})
    elif not post and p=="/marketcycle04":h.send(HTML,"text/html; charset=utf-8")
    elif not post and p=="/marketcycle04/status":
        with LOCK:
            d={k:v for k,v in STATE.items() if k not in ("summary","quality","monthly","trades","coverage","errors","csv_bytes")};d["error_preview"]=STATE["errors"][:8]
        h.js(d)
    elif not post and p=="/marketcycle04/results":
        with LOCK:d=dict(scan_id=STATE.get("scan_id"),summary=STATE["summary"],quality=STATE.get("quality",[]),monthly=STATE.get("monthly",[]),trades=STATE["trades"])
        h.js(d)
    elif not post and p=="/marketcycle04/csv":
        with LOCK:
            ok=STATE["status"]=="done" and q.get("scan_id",[""])[0]==STATE.get("scan_id");b=STATE.get("csv_bytes");name=STATE.get("csv_name")
        if not ok or not b:h.js({"error":"scan again"},409)
        else:h.send(b,"text/csv; charset=utf-8",filename=name)
    else:h.js({"error":"not found"},404)
    return True
