"""MARKET CYCLE V0.1: retrospective BTC reversal labels and KRW breadth snapshots."""
import csv,io,math,statistics,threading,time
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor,as_completed
from urllib.parse import parse_qs
VERSION="BITHUMB MARKET CYCLE V0.1"
STEP=14400;DAY=86400;LEADS=(24,12,8,4,0)
LOCK=threading.Lock()
STATE=dict(status="idle",phase="대기",done=0,total=0,summary=[],events=[],timeline=[],coverage=[],errors=[])
def patch(**kw):
    with LOCK:STATE.update(kw)
def pct(a,b):return 100*(a/b-1) if b>0 else None
def avg(a):return statistics.fmean(a) if a else None
def valid_map(rows,ctx):return {r[0]:r for r in rows if ctx["r131valid"](r)}
def view(by,t):
    seq=[by.get(k) for k in range(t-12*STEP,t,STEP)]
    if any(r is None for r in seq):return None
    last=seq[-1];prev=seq[-2]
    cl=last[4];ma=statistics.fmean(x[4] for x in seq[-5:]);ma_prev=statistics.fmean(x[4] for x in seq[-6:-1])
    q=sum(x[6] for x in seq[-6:]);q0=sum(x[6] for x in seq[:6])
    return dict(ret4=pct(cl,prev[4]),ret24=pct(cl,seq[-7][4]),ma5_above=cl>ma,
        ma5_cross=cl>ma and prev[4]<=ma_prev,ma5_down=cl<ma and prev[4]>=ma_prev,
        new_high=last[2]>max(x[2] for x in seq[-7:-1]),new_low=last[3]<min(x[3] for x in seq[-7:-1]),
        q=q,q0=q0,price=cl)
def summarize(events,tl):
    result=[]
    metrics=("btc_ret4","btc_ret24","btc_ma5_above","up4_pct","up24_pct","median_alt_ret24","turnover24_change_pct","above_ma5_pct","cross_up_pct","cross_down_pct","new_high_pct","new_low_pct","strong_vs_btc_pct")
    for label in ("START","START_CONTROL","END","END_CONTROL"):
        group=[e for e in events if e["label"]==label and e["selected"]]
        for lead in LEADS:
            rows=[tl.get(e["event_ts"]-lead*3600) for e in group]
            rows=[r for r in rows if r and r["usable"]]
            z=dict(record_type="summary",label=label,lead_hours=lead,events=len(group),usable_events=len(rows))
            for k in metrics:
                vals=[float(r[k]) for r in rows if r.get(k) is not None]
                z[k+"_median"]=statistics.median(vals) if vals else None
                z[k+"_n"]=len(vals)
            result.append(z)
    return result
def run(ctx,mode):
    begin=time.monotonic()
    try:
        now=ctx["now"];candles=ctx["candles"];iso=ctx["iso"];end=int(now().timestamp())
        probe=candles("KRW-BTC",240,end,8,latest=True)
        if len(probe)<2:raise ValueError("BTC 봉 경계 확인 실패")
        anchor=probe[-1][0]%STEP;cut=(end-anchor)//STEP*STEP+anchor
        if not any(r[0]==cut-STEP and ctx["r131valid"](r) for r in probe):raise ValueError("완료 4시간봉 지연")
        # Fixed research month, no future data, including lead observations before November.
        start=int(datetime(2026,11,1,tzinfo=ctx["KST"]).timestamp())
        month_end=int(datetime(2026,12,1,tzinfo=ctx["KST"]).timestamp())
        first=((start-anchor+STEP-1)//STEP)*STEP+anchor
        last=min(cut,month_end)
        if last<first+DAY:raise ValueError("연구 기간 데이터 부족")
        times=list(range(first-DAY,last+1,STEP))
        earliest=times[0]-14*DAY-STEP
        pages=math.ceil((cut-earliest)/STEP/200)
        universe=sorted({x["market"] for x in ctx["api"]("market/all") if x["market"].startswith("KRW-") and x["market"][4:] not in ctx["STABLE"] and x["market"]!="KRW-BTC"})
        total=len(universe)
        if mode=="sample" and total>80:universe=[universe[i*total//80] for i in range(80)]
        if not universe:raise ValueError("시장 목록 없음")
        btc=valid_map(candles("KRW-BTC",240,cut,200,pages=pages),ctx)
        bv={t:view(btc,t) for t in times}
        patch(phase="전체 시장 4시간봉 수집",total=len(universe),universe=len(universe),total_universe=total,mode=mode,period_start=iso(first),data_end=iso(cut))
        agg={t:dict(eligible=0,vals=[]) for t in times}
        coverage=[];errors=[]
        def fetch(m):
            by=valid_map(candles(m,240,cut,200,pages=pages),ctx)
            oldest=min(by,default=None);z=[]
            for t in times:
                # At least one observed completed candle 14 days or more before t.
                eligible=oldest is not None and oldest+STEP<=t-14*DAY
                if eligible:z.append((t,view(by,t)))
            return oldest,len(by),z
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs={pool.submit(fetch,m):m for m in universe}
            for f in as_completed(jobs):
                m=jobs[f]
                try:
                    oldest,n,z=f.result()
                    for t,v in z:
                        agg[t]["eligible"]+=1
                        if v is not None:agg[t]["vals"].append(v)
                    coverage.append(dict(record_type="coverage",market=m,bars=n,oldest=iso(oldest) if oldest is not None else None,eligible_windows=len(z),valid_windows=sum(v is not None for t,v in z),status="ok" if n else "missing"))
                except Exception as e:
                    errors.append(dict(record_type="error",market=m,error=str(e)));coverage.append(dict(record_type="coverage",market=m,status="error"))
                with LOCK:STATE["done"]+=1;STATE["error_count"]=len(errors)
        patch(phase="시장 전환 역추적")
        tl={}
        for t in times:
            a=agg[t];rs=a["vals"];n=len(rs);eligible=a["eligible"];b=bv[t]
            # Coverage against historically eligible observed markets, plus conservative universe floor.
            usable=bool(b and n>=max(1,math.ceil(.8*eligible),math.ceil(.6*len(universe))))
            z=dict(record_type="timeline",time=iso(t),ts=t,eligible=eligible,valid=n,coverage_pct=100*n/eligible if eligible else None,usable=usable)
            if b:z.update(btc_price=b["price"],btc_ret4=b["ret4"],btc_ret24=b["ret24"],btc_ma5_above=int(b["ma5_above"]),btc_ma5_cross=int(b["ma5_cross"]))
            if n:
                q=sum(r["q"] for r in rs);q0=sum(r["q0"] for r in rs)
                z.update(up4_pct=100*sum(r["ret4"]>0 for r in rs)/n,up24_pct=100*sum(r["ret24"]>0 for r in rs)/n,
                    median_alt_ret24=statistics.median(r["ret24"] for r in rs),turnover24_krw=q,turnover24_prev_krw=q0,
                    turnover24_change_pct=pct(q,q0),above_ma5_pct=100*sum(r["ma5_above"] for r in rs)/n,
                    cross_up_pct=100*sum(r["ma5_cross"] for r in rs)/n,cross_down_pct=100*sum(r["ma5_down"] for r in rs)/n,
                    new_high_pct=100*sum(r["new_high"] for r in rs)/n,new_low_pct=100*sum(r["new_low"] for r in rs)/n,
                    strong_vs_btc_pct=100*sum(r["ret24"]>b["ret24"] for r in rs)/n if b else None)
            tl[t]=z
        # Nonoverlapping episodes across all four classes: earliest qualifying timestamp first.
        events=[];next_allowed=0
        for t in range(first,last,STEP):
            if t+DAY>last:continue
            b=bv.get(t);future=bv.get(t+DAY)
            if not b or not future:continue
            prior=b["ret24"];fwd=pct(future["price"],b["price"])
            if prior<=-1.5:label="START" if fwd>=2 else "START_CONTROL"
            elif prior>=2:label="END" if fwd<=-1.5 else "END_CONTROL"
            else:continue
            # Select separately for each class below; raw windows remain auditable.
            events.append(dict(record_type="event",event_ts=t,event_time=iso(t),label=label,prior_btc24_pct=prior,future_btc24_pct=fwd,
                future_alt24_median=tl[t+DAY].get("median_alt_ret24"),future_alt24_up_pct=tl[t+DAY].get("up24_pct"),future_alt_usable=tl[t+DAY]["usable"],selected=False))
        # Deduplicate per label; comparison groups can overlap in time, explicitly documented.
        next_by={}
        for e in events:
            t=e["event_ts"];k=e["label"]
            if t>=next_by.get(k,0):
                e["selected"]=True;next_by[k]=t+DAY
        summary=summarize(events,tl)
        leads=[]
        for e in events:
            if not e["selected"]:continue
            for h in LEADS:
                z=dict(tl[e["event_ts"]-h*3600],record_type="lead",event_ts=e["event_ts"],event_time=e["event_time"],label=e["label"],lead_hours=h,selected=True)
                leads.append(z)
        meta=dict(record_type="settings",version=VERSION,mode=mode,period_start=iso(first),data_end=iso(cut),period_end=iso(last),
            universe=len(universe),total_universe=total,eligible_rule="observed completed candle >=14d before snapshot",start_prior_pct=-1.5,start_future_pct=2,end_prior_pct=2,end_future_pct=-1.5,
            dedup="24h per label; different labels may overlap",coverage_rule=">=80% eligible and >=60% current sample",survivorship="current listed markets only")
        allrows=[meta]+summary+events+leads+list(tl.values())+coverage+errors
        fields=list(dict.fromkeys(k for r in allrows for k in r));buf=io.StringIO();w=csv.DictWriter(buf,fieldnames=fields);w.writeheader();w.writerows(allrows)
        name="BITHUMB_MARKET_CYCLE_V0_1_"+mode.upper()+"_"+now().astimezone(ctx["KST"]).strftime("%Y%m%d%H%M")+".csv"
        patch(status="done",phase="완료",summary=summary,events=[e for e in events if e["selected"]],timeline=list(tl.values()),coverage=coverage,errors=errors,error_count=len(errors),csv_bytes=("\ufeff"+buf.getvalue()).encode(),csv_name=name,elapsed_seconds=round(time.monotonic()-begin,1))
    except Exception as e:patch(status="error",phase="실패",errors=[dict(error=str(e))],error_count=1)
def start(ctx,mode):
    with LOCK:
        if STATE["status"]=="running":return False
        STATE.clear();STATE.update(status="running",phase="준비",done=0,total=0,summary=[],events=[],timeline=[],coverage=[],errors=[],error_count=0,scan_id=str(time.time_ns()))
    threading.Thread(target=run,args=(ctx,mode),daemon=True).start();return True
HTML=r"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BITHUMB MARKET CYCLE V0.1</title><style>
*{box-sizing:border-box}body{max-width:900px;margin:auto;padding:14px;background:#f5f8f7;color:#172a23;font:14px/1.6 system-ui}section{background:white;border:1px solid #d7e3dd;border-radius:12px;margin:12px 0;padding:14px}h1{font-size:23px}h2{font-size:17px}small{display:block;color:#53645d}button,a,select{font:inherit;border:1px solid #a8bfb3;border-radius:8px;padding:10px;background:white;color:#176345;text-decoration:none;display:inline-block;margin:4px 0}button{background:#176345;color:white;width:100%}button:disabled{opacity:.5}progress{width:100%}pre{white-space:pre-wrap;color:#b33b39}.scroll{overflow:auto}table{border-collapse:collapse;white-space:nowrap;width:100%;font-size:12px}td,th{padding:7px;border-bottom:1px solid #ddd;text-align:right}td:first-child,th:first-child{text-align:left}</style>
<h1>BITHUMB MARKET CYCLE V0.1</h1><small>2026년 11월 · 시장 반등 시작/종료 역추적 연구 · 자동 주문 없음</small><a href="/live29">← 통합 LIVE</a>
<section><label>검색 대상 <select id="mode"><option value="all">전체 KRW 알트코인</option><option value="sample">80종목 빠른 표본</option></select></label><button id="go">11월 역추적 시작</button><p id="phase">대기</p><progress id="bar" max="1" value="0"></progress><p id="info"></p><pre id="errors"></pre><small>완료 4시간봉. BTC 직전 24h -1.5% 이하→이후 +2% 이상은 반등 시작, 직전 +2% 이상→이후 -1.5% 이하는 상승 종료. 그 외 같은 직전 조건의 비교군. 분류별 24h 중복 제거, 서로 다른 분류는 기간이 겹칠 수 있음. 미래값은 사후 라벨에만 사용. 현재 상장 종목 중 14일 이상 앞선 캔들이 확인되는 종목만 집계(정확한 상장일 아님). 스테이블코인·BTC 제외. 누락 봉 제외. 유효율 80% 및 선택 종목의 60% 이상 확보 시 비교. 거래대금은 동일 시점 유효 종목의 최근/직전 24h 합계 비교.</small></section>
<section><h2>전환 사례</h2><div class="scroll"><table id="events"></table></div><small>전환 후보는 BTC 기준의 연구 정의이며 실제 알트시장 고점/저점 확정이 아님.</small></section>
<section><h2>전환 직전 지표 비교 (중앙값)</h2><label>시점 <select id="lead"><option value="24">24시간 전</option><option value="12">12시간 전</option><option value="8">8시간 전</option><option value="4" selected>4시간 전</option><option value="0">전환 기준 시점</option></select></label><div class="scroll"><table id="summary"></table></div><small>사례 수가 작고 현재 상장 종목에 한정된 사후 탐색. 매수·매도 추천 및 미래 확률 아님.</small><a id="csv" hidden>전체 CSV 받기</a></section>
<script>
const $=x=>document.getElementById(x),labels={START:'반등 시작',START_CONTROL:'반등 없음 비교',END:'상승 종료',END_CONTROL:'종료 없음 비교'};let summary=[],loaded=null,busy=false,starting=false;
const fmt=v=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(2):'—';
function table(id,headers,rows){let h=$(id);h.replaceChildren();for(let [i,r] of [headers,...rows].entries()){let tr=document.createElement('tr');for(let v of r){let c=document.createElement(i?'td':'th');c.textContent=v??'—';tr.append(c)}h.append(tr)}}
function draw(){let k=Number($('lead').value);table('summary',['분류','전체/유효','BTC 4h%','BTC 24h%','상승 4h%','상승 24h%','알트 24h 중앙%','거래대금 변화%','MA5 위%','상향돌파%','하향돌파%','신고가%','신저가%','BTC 대비 강세%'],summary.filter(r=>r.lead_hours===k).map(r=>[labels[r.label],r.events+'/'+r.usable_events,...['btc_ret4','btc_ret24','up4_pct','up24_pct','median_alt_ret24','turnover24_change_pct','above_ma5_pct','cross_up_pct','cross_down_pct','new_high_pct','new_low_pct','strong_vs_btc_pct'].map(x=>fmt(r[x+'_median']))]))}
$('lead').onchange=draw;
async function poll(){if(busy||starting)return;busy=true;try{let res=await fetch('/marketcycle01/status',{cache:'no-store'});if(!res.ok)throw Error('HTTP '+res.status);let s=await res.json();$('go').disabled=$('mode').disabled=s.status==='running';$('phase').textContent=s.phase+' '+s.done+'/'+s.total;$('bar').max=Math.max(1,s.total);$('bar').value=s.done;$('info').textContent=s.universe?'대상 '+s.universe+'/'+s.total_universe+' · 오류 '+(s.error_count||0)+' · '+(s.elapsed_seconds??'—')+'초':'';$('errors').textContent=(s.error_preview||[]).map(e=>(e.market||'')+' '+e.error).join('\n');if(s.status==='done'&&loaded!==s.scan_id){let r=await fetch('/marketcycle01/results',{cache:'no-store'});if(!r.ok)throw Error('결과 HTTP '+r.status);let d=await r.json();if(d.scan_id!==s.scan_id)return;loaded=s.scan_id;summary=d.summary;table('events',['시각','분류','직전 BTC 24h%','이후 BTC 24h%','이후 알트 중앙%','이후 알트 상승 비율%'],d.events.map(e=>[e.event_time,labels[e.label],fmt(e.prior_btc24_pct),fmt(e.future_btc24_pct),e.future_alt_usable?fmt(e.future_alt24_median):'미확인',e.future_alt_usable?fmt(e.future_alt24_up_pct):'미확인']));draw();$('csv').href='/marketcycle01/csv?scan_id='+encodeURIComponent(loaded);$('csv').hidden=false}}catch(e){$('phase').textContent='연결 오류: '+e.message}finally{busy=false}}
$('go').onclick=async()=>{if(starting||busy)return;starting=true;$('go').disabled=true;try{let r=await fetch('/marketcycle01/start?mode='+$('mode').value,{method:'POST'});if(!r.ok||!(await r.json()).started)throw Error('검색 실행 중');loaded=null;$('csv').hidden=true;$('events').replaceChildren();$('summary').replaceChildren()}catch(e){$('phase').textContent=e.message}finally{starting=false;poll()}};poll();setInterval(poll,2000);
</script></html>"""
def handle(h,u,ctx,post=False):
    p=u.path
    if not(p=="/marketcycle01" or p.startswith("/marketcycle01/")):return False
    q=parse_qs(u.query)
    if post and p=="/marketcycle01/start":
        mode=q.get("mode",["all"])[0]
        if mode not in ("all","sample"):h.js({"error":"invalid mode"},400)
        else:h.js({"started":start(ctx,mode)})
    elif not post and p=="/marketcycle01":h.send(HTML,"text/html; charset=utf-8")
    elif not post and p=="/marketcycle01/status":
        with LOCK:
            d={k:v for k,v in STATE.items() if k not in ("summary","events","timeline","coverage","errors","csv_bytes")};d["error_preview"]=STATE["errors"][:8]
        h.js(d)
    elif not post and p=="/marketcycle01/results":
        with LOCK:d=dict(scan_id=STATE.get("scan_id"),summary=STATE["summary"],events=STATE["events"])
        h.js(d)
    elif not post and p=="/marketcycle01/csv":
        with LOCK:
            ok=STATE["status"]=="done" and q.get("scan_id",[""])[0]==STATE.get("scan_id")
            b=STATE.get("csv_bytes");name=STATE.get("csv_name")
        if not ok or not b:h.js({"error":"scan again"},409)
        else:h.send(b,"text/csv; charset=utf-8",filename=name)
    else:h.js({"error":"not found"},404)
    return True
