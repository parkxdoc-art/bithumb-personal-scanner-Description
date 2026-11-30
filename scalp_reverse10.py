"""SCALP REVERSE V0.10 LIGHT: paired causal T415 candidate audit; no orders."""
import csv,io,math,statistics,threading,time
from concurrent.futures import ThreadPoolExecutor,as_completed
from urllib.parse import parse_qs
from market_cycle03 import collect,validmap,net,med
from datetime import datetime
from scalp_reverse09 import signal_rows,metrics,market_collect
VERSION="BITHUMB SCALP REVERSE V0.10 LIGHT"
H=3600;D=86400;S=14400
LOCK=threading.Lock()
STATE=dict(status="idle",phase="대기",done=0,total=0,summary=[],details=[],errors=[])
RULES={"A":"기존 C2","B":"C2 + 고점 대비 하락폭 12% 이상","C":"C2 + 20봉 등락률 -10% 이하","D":"C2 + 고점 대비 12% 하락 + 양봉 0.8% 이상"}
def patch(**kw):
    with LOCK:STATE.update(kw)
def classify(z):
    B=z["pullback_pct"]>=12
    C=z["window_change_pct"]<=-10
    for k,v in zip(RULES,(True,B,C,B and z["body_pct"]>=.8)):z["pass_"+k]=v
def choose(rows):
    cooldown={}
    for z in rows:
        for k in RULES:
            key=(z["market"],k);ok=z["pass_"+k] and z["ts"]>=cooldown.get(key,0)
            z["selected_"+k]=ok
            if ok:cooldown[key]=z["ts"]+D
def priority(r):
    # Liquidity known before entry; deterministic ties. Missing turnover ranked last.
    q=r.get("turnover24_coin")
    return (q is None,-q if q is not None else 0.,r["market"])
def portfolio(rows,rule,cap,suf,fee,scope):
    # Decisions use only signal-time inputs, never future outcome validity.
    # Full allocation, one position, realized-equity drawdown only.
    pool=[r for r in rows if r["pass_"+rule]]
    pool.sort(key=lambda r:(r["ts"],*priority(r)))
    daily={};cool={};until=-1;wealth=peak=1.;dd=0.;streak=longest=0
    log=[];values=[];unknown=0;skipped_win=skipped_loss=0;skipped_unknown=0;count=0;known_stops=0;gap_chain=False
    for r in pool:
        t=r["ts"];m=r["market"];day=r["time"][:10];v=r.get("exit_net"+suf)
        z=dict(record_type="portfolio_event",scope=scope,rule=rule,fee_per_side_pct=fee,daily_cap=cap,market=m,ts=t,time=r["time"],rank_turnover24=r.get("turnover24_coin"),hypothetical_net=v)
        if t<cool.get(m,0):reason="COOLDOWN"
        elif t<until:reason="POSITION_BUSY"
        elif daily.get(day,0)>=cap:reason="DAILY_CAP"
        else:
            reason="ENTRY";count+=1;daily[day]=daily.get(day,0)+1;cool[m]=t+D
            if v is None:
                # Keep an unresolved entry, reserve full four hours; no ex-post skipping.
                unknown+=1;until=t+4*H;gap_chain=True;streak=0
            else:
                until=t+max(H,r["exit_min"+suf]*60)
                values.append(v);wealth*=1+v/100;peak=max(peak,wealth);dd=min(dd,100*(wealth/peak-1))
                if r["exit_reason"+suf].startswith("STOP"):
                    known_stops+=1;streak+=1;longest=max(longest,streak)
                else:streak=0
            z.update(exit_ts_proxy=until,exit_reason=r.get("exit_reason"+suf),known_equity_proxy_pct=100*(wealth-1))
        if reason!="ENTRY":
            if v is None:skipped_unknown+=1
            elif v>0:skipped_win+=1
            elif v<0:skipped_loss+=1
        z["decision"]=reason;log.append(z)
    w=[v for v in values if v>0];l=[v for v in values if v<0]
    # With unresolved entries the known-only equity is explicitly not a complete account result.
    z=dict(record_type="portfolio_summary",scope=scope,rule=rule,label=RULES[rule],fee_per_side_pct=fee,daily_cap=cap,
        signals=len(pool),entries=count,valid=len(values),missing=unknown,account_complete=unknown==0,
        max_daily=max(daily.values(),default=0),trade_days=len(daily),mean_net=statistics.fmean(values) if values else None,
        win_pct=100*len(w)/len(values) if values else None,profit_factor=sum(w)/-sum(l) if l else None,
        compound_pct=100*(wealth-1) if values and not gap_chain else None,realized_mdd_pct=dd if values and not gap_chain else None,
        known_only_compound_pct=100*(wealth-1) if values else None,known_only_mdd_pct=dd if values else None,
        max_consecutive_stops=longest,stop_count=known_stops,
        skip_busy=sum(r["decision"]=="POSITION_BUSY" for r in log),skip_cap=sum(r["decision"]=="DAILY_CAP" for r in log),
        skip_cooldown=sum(r["decision"]=="COOLDOWN" for r in log),skipped_win=skipped_win,skipped_loss=skipped_loss,skipped_unknown=skipped_unknown)
    return z,log
def summarize(rows,start,cut):
    out=[];events=[]
    split=start+(cut-start)*2//3
    for scope in ("ALL","EARLY","LATE"):
        pool=[r for r in rows if scope=="ALL" or (r["ts"]<split)==(scope=="EARLY")]
        base=[r for r in pool if r["selected_A"]]
        for k,label in RULES.items():
            for group,rs in (("INDEPENDENT",[r for r in pool if r["selected_"+k]]),("PASS",[r for r in base if r["pass_"+k]]),("FAIL",[r for r in base if not r["pass_"+k]])):
                for fee,suf in ((.04,""),(.25,"_fee25")):
                    met=metrics(rs,suf)
                    met["wins"]=sum(r.get("exit_net"+suf,0)>0 for r in rs)
                    met["losses"]=sum(r.get("exit_net"+suf,0)<0 for r in rs)
                    out.append(dict(record_type="summary",scope=scope,rule=k,label=label,group=group,fee_per_side_pct=fee,base_signals=len(base),**met))
            # A single chronological portfolio per rule, fee and cap. No artificial resets at the split.
            if scope=="ALL":
                for fee,suf in ((.04,""),(.25,"_fee25")):
                    for cap in (3,4):
                        z,logs=portfolio(pool,k,cap,suf,fee,scope);out.append(z);events.extend(logs)
    return out,events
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
        patch(phase="4h 선별 → 후보 1h → 4개 조건 비교",total=len(markets),universe=len(markets),days=days,mode=mode)
        coverage=[];errors=[];rows=[]
        def work(m):
            by,c=market_collect(m,cut4,start,ctx)
            rr,cc=signal_rows(m,by,start,cut,anchor,ctx)
            return rr,[dict(record_type="market_coverage",market=m,**c),cc]
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs={pool.submit(work,m):m for m in markets}
            for f in as_completed(jobs):
                m=jobs[f]
                try:rr,cc=f.result();rows.extend(rr);coverage.extend(cc)
                except Exception as e:errors.append(dict(record_type="error",market=m,error=repr(e)))
                with LOCK:STATE["done"]+=1;STATE["error_count"]=len(errors)
        patch(phase="동일 조건 비교 및 계좌 모의검증")
        rows.sort(key=lambda r:(r["ts"],r["market"]))
        for r in rows:classify(r)
        choose(rows);summary,events=summarize(rows,start,cut)
        meta=dict(record_type="settings",version=VERSION,days=days,mode=mode,period=precision,universe=len(markets),total_universe=total,start=ctx["iso"](start),end=ctx["iso"](cut),
            raw_signals=len(rows),selected_signals=sum(r["selected_A"] for r in rows),elapsed_seconds=round(time.monotonic()-begin,1),
            notes="Frozen recent endpoint 2026-11-30 00:00 KST; HOLDOUT ends 90 days earlier, outside V0.9 recent 90-day signal window, not proof of never used by any earlier project. C2 entry and 2/-0.7 net, 4h exit same as V0.9. B pullback>=12, C 20-bar change<=-10, D B plus signal body>=0.8. Independent 24h signal cooldown; PASS/FAIL on baseline. Portfolio uses raw passing signals; one position full capital, daily 3/4 entries KST, cooldown after actual simulated entry, simultaneous signals by descending prior 24h turnover then market, missing turnover last. No outcome-dependent selection; unknown outcomes reserve 4h and invalidate full compound/MDD; known-only proxy separately. Hourly exit time rounded to candle end, minimum 1h hold for gap exits. Realized equity MDD, not intratrade. No slippage, no tick rounding, current listed universe and 14-day observed history, missing data not fabricated, no orders.")
        allrows=[meta]+summary+rows+events+coverage+errors
        fields=list(dict.fromkeys(k for r in allrows for k in r));b=io.StringIO();w=csv.DictWriter(b,fieldnames=fields);w.writeheader();w.writerows(allrows)
        name="BITHUMB_SCALP_REVERSE_V0_10_LIGHT_"+str(days)+"D_"+mode.upper()+"_"+precision.upper()+"_"+ctx["now"]().astimezone(ctx["KST"]).strftime("%Y%m%d%H%M")+".csv"
        patch(status="done",phase="완료",summary=summary,meta=meta,errors=errors,error_count=len(errors),csv_bytes=("\ufeff"+b.getvalue()).encode(),csv_name=name,elapsed=round(time.monotonic()-begin,1))
    except Exception as e:patch(status="error",phase="실패",errors=[dict(error=repr(e))],error_count=1)
def start(ctx,days,mode,precision):
    with LOCK:
        if STATE["status"]=="running":return False
        STATE.clear();STATE.update(status="running",phase="준비",done=0,total=0,summary=[],errors=[],error_count=0,scan_id=str(time.time_ns()))
    threading.Thread(target=run,args=(ctx,days,mode,precision),daemon=True).start();return True
HTML=r"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BITHUMB SCALP REVERSE V0.10 LIGHT</title><style>
*{box-sizing:border-box}[hidden]{display:none!important}body{max-width:900px;margin:auto;padding:14px;background:#f5f8f7;color:#172a23;font:14px/1.6 system-ui}section{background:white;border:1px solid #d7e3dd;border-radius:12px;margin:12px 0;padding:14px}h1{font-size:23px}h2{font-size:17px}small{display:block;color:#53645d}button,a,select{font:inherit;border:1px solid #a8bfb3;border-radius:8px;padding:10px;background:white;color:#176345;text-decoration:none;display:inline-block;margin:4px 0}button{background:#176345;color:white;width:100%}button:disabled{opacity:.5}progress{width:100%}pre{white-space:pre-wrap;color:#b33b39}.scroll{overflow:auto}table{border-collapse:collapse;white-space:nowrap;width:100%;font-size:12px}td,th{padding:7px;border-bottom:1px solid #ddd;text-align:right}td:first-child,th:first-child{text-align:left}</style>
<h1>BITHUMB SCALP REVERSE V0.10 LIGHT</h1><small>C2 최종 후보 · 이전 기간 검증 · 하루 3/4회 모의계좌 · 자동 주문 없음</small><a href="/live29">← 통합 LIVE</a>
<section><label>기간 <select id="days"><option value="30">30일</option><option value="90">90일</option></select></label> <label>대상 <select id="mode"><option value="sample">80종목</option><option value="all">전체 KRW 알트</option></select></label> <label>검증 구간 <select id="precision"><option value="holdout">이전 기간 (9/1 이전)</option><option value="recent">최근 기간 (11/30 이전)</option></select></label><button id="go">최종 후보 백테스트 시작</button><p id="phase">대기</p><progress id="bar" max="1" value="0"></progress><p id="info"></p><pre id="errors"></pre><small>기존 C2 + B(고점 대비 12% 하락), C(20봉 -10%), D(B + 양봉 0.8% 이상). 순익절 +2%, 순손절 -0.7%, 4h. 기존 최근 90일보다 앞선 기간 기본. 현재 상장 종목 기준. 4h 후보 선별 후 1h만 추가 조회. 실제 주문 없음.</small></section>
<section><h2>최종 후보 검증</h2><label>보기 <select id="h"><option>INDEPENDENT</option><option>PASS</option><option>FAIL</option><option value="P3">모의계좌 하루 3회</option><option value="P4">모의계좌 하루 4회</option></select></label> <label>구간 <select id="scope"><option>ALL</option><option>EARLY</option><option>LATE</option></select></label> <label>편도 수수료 <select id="fee"><option value="0.04">0.04%</option><option value="0.25">0.25%</option></select></label><div class="scroll"><table id="summary"></table></div><small>PASS/FAIL 동일 기존 C2 사례, INDEPENDENT 개별 검색식 24h 중복 제한. 모의계좌는 전체 기간·동시 1종목·전액 가상 배분·동시 신호는 직전 24h 거래대금 순. 누락 진입은 4h 예약 및 완전한 누적/MDD 표시 금지; 확인 거래만의 참고값 별도. 봉 단위 손절 우선, MDD는 청산 시점 기준. CSV에 모든 탈락/누락/계좌 이벤트 포함.</small><a id="csv" hidden>전체 CSV 받기</a></section>
<script>
const $=x=>document.getElementById(x);let data=[],loaded=null,busy=false,starting=false;
const f=v=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(2):'—';
function table(id,heads,rows){let h=$(id);h.replaceChildren();for(let [i,r] of [heads,...rows].entries()){let tr=document.createElement('tr');for(let v of r){let c=document.createElement(i?'td':'th');c.textContent=v??'—';tr.append(c)}h.append(tr)}}
function draw(){let g=$('h').value,fee=Number($('fee').value),pf=g==='P3'||g==='P4';$('scope').disabled=pf;if(pf){table('summary',['조건','진입','유효','누락','일 최다','평균%','승률%','PF','누적%','실현 MDD%','확인분 누적 참고%','확인분 MDD%','연속 손절(확인분)','보유중 제외','횟수 제외','중복 제외','놓친 수익 신호'],data.filter(r=>r.record_type==='portfolio_summary'&&r.daily_cap===Number(g[1])&&r.fee_per_side_pct===fee).map(r=>[r.rule+' '+r.label,r.entries,r.valid,r.missing,r.max_daily,f(r.mean_net),f(r.win_pct),f(r.profit_factor),f(r.compound_pct),f(r.realized_mdd_pct),f(r.known_only_compound_pct),f(r.known_only_mdd_pct),r.max_consecutive_stops,r.skip_busy,r.skip_cap,r.skip_cooldown,r.skipped_win]))}else{table('summary',['조건','신호','유효','누락','평균%','중앙%','승률%','익절','손절','PF','상위2 제외%'],data.filter(r=>r.record_type==='summary'&&r.scope===$('scope').value&&r.group===g&&r.fee_per_side_pct===fee).map(r=>[r.rule+' '+r.label,r.signals,r.valid,r.missing,f(r.mean_net),f(r.median_net),f(r.win_pct),r.target_count,r.stop_count,f(r.profit_factor),f(r.trim_top2_mean)]))}}
$('scope').onchange=$('h').onchange=$('fee').onchange=draw;
function opts(){$('mode').options[1].disabled=$('days').value==='90';if($('mode').options[1].disabled)$('mode').value='sample'}
$('days').onchange=opts;opts();
async function poll(){if(busy||starting)return;busy=true;try{let r=await fetch('/scalpreverse10/status',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);let s=await r.json();$('go').disabled=$('days').disabled=$('mode').disabled=$('precision').disabled=s.status==='running';$('phase').textContent=s.phase+' '+s.done+'/'+s.total;$('bar').max=Math.max(1,s.total);$('bar').value=s.done;$('info').textContent=s.universe?'대상 '+s.universe+' · 오류 '+(s.error_count||0)+' · '+(s.elapsed??'—')+'초':'';$('errors').textContent=(s.error_preview||[]).map(e=>(e.market||'')+' '+e.error).join('\n');if(s.status==='done'&&loaded!==s.scan_id){let rr=await fetch('/scalpreverse10/results',{cache:'no-store'});if(!rr.ok)throw Error('결과 HTTP '+rr.status);let d=await rr.json();if(d.scan_id!==s.scan_id)return;loaded=s.scan_id;data=d.summary;draw();$('csv').href='/scalpreverse10/csv?scan_id='+encodeURIComponent(loaded);$('csv').hidden=false;$('info').textContent+=' · '+d.meta.start+' ~ '+d.meta.end+' · C2 '+d.meta.selected_signals}}catch(e){$('phase').textContent='연결 오류: '+e.message}finally{busy=false}}
$('go').onclick=async()=>{if(starting||busy)return;starting=true;$('go').disabled=true;try{let r=await fetch('/scalpreverse10/start?mode='+$('mode').value+'&days='+$('days').value+'&precision='+$('precision').value,{method:'POST'});if(!r.ok||!(await r.json()).started)throw Error('검색 실행 중');loaded=null;$('csv').hidden=true;$('summary').replaceChildren()}catch(e){$('phase').textContent=e.message}finally{starting=false;poll()}};poll();setInterval(poll,2000);
</script></html>"""
def handle(h,u,ctx,post=False):
    p=u.path
    if not(p=="/scalpreverse10" or p.startswith("/scalpreverse10/")):return False
    q=parse_qs(u.query)
    if post and p=="/scalpreverse10/start":
        mode=q.get("mode",["sample"])[0];days=q.get("days",["30"])[0];precision=q.get("precision",["holdout"])[0]
        if precision not in ("holdout","recent") or mode not in ("all","sample") or days not in ("30","90") or (days=="90" and mode=="all"):h.js({"error":"invalid options"},400)
        else:h.js({"started":start(ctx,int(days),mode,precision)})
    elif not post and p=="/scalpreverse10":h.send(HTML,"text/html; charset=utf-8")
    elif not post and p=="/scalpreverse10/status":
        with LOCK:
            d={k:v for k,v in STATE.items() if k not in ("summary","details","errors","csv_bytes","meta")};d["error_preview"]=STATE["errors"][:8]
        h.js(d)
    elif not post and p=="/scalpreverse10/results":
        with LOCK:d=dict(scan_id=STATE.get("scan_id"),summary=STATE["summary"],meta=STATE.get("meta",{}))
        h.js(d)
    elif not post and p=="/scalpreverse10/csv":
        with LOCK:
            ok=STATE["status"]=="done" and q.get("scan_id",[""])[0]==STATE.get("scan_id");b=STATE.get("csv_bytes");name=STATE.get("csv_name")
        if not ok or not b:h.js({"error":"scan again"},409)
        else:h.send(b,"text/csv; charset=utf-8",filename=name)
    else:h.js({"error":"not found"},404)
    return True
