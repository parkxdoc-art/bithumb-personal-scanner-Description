"""BITHUMB MTF ZONE V0.1 research. Daily confirmed swing zones -> 1h reaction -> 15m entry study."""
import csv,io,math,statistics,threading,time
from concurrent.futures import ThreadPoolExecutor,as_completed
from urllib.parse import parse_qs

VERSION="BITHUMB MTF ZONE V0.1"
D=86400; H=3600; M15=900
TURNOVER_MIN=300_000_000
HORIZONS=(4,8,16)
LOCK=threading.Lock()
STATE={"status":"idle","phase":"대기","done":0,"total":0,"summary":[],"trades":[],"coverage":[],"errors":[]}

def patch(**kw):
    with LOCK: STATE.update(kw)
def avg(a): return statistics.fmean(a) if a else None
def pct(a,b): return 100*(a/b-1) if b else None
def net(a,b,fee): return 100*(a/b*(1-fee)/(1+fee)-1) if b else None
def valid(r,ctx): return bool(r) and ctx["r131valid"](r)
def consecutive(by,end,step,n):
    a=[by.get(end-i*step) for i in range(n,0,-1)]
    return a if all(x is not None for x in a) else None

def zones(daily,cut,ctx):
    # Only pivots with three later completed daily candles are confirmed.
    rows=[r for r in daily if r[0]+D<=cut and valid(r,ctx)]
    rows=rows[-120:]
    if len(rows)<25:return [],[]
    lows=[];highs=[]
    for i in range(3,len(rows)-3):
        r=rows[i]
        if r[3]<=min(x[3] for x in rows[i-3:i]+rows[i+1:i+4]):
            lows.append((r[3],r[0]))
        if r[2]>=max(x[2] for x in rows[i-3:i]+rows[i+1:i+4]):
            highs.append((r[2],r[0]))
    def cluster(points):
        points=sorted(points)
        groups=[]
        for p,t in points:
            if not groups or abs(p-statistics.median(x[0] for x in groups[-1]))/statistics.median(x[0] for x in groups[-1])>.008:
                groups.append([(p,t)])
            else:groups[-1].append((p,t))
        out=[]
        for g in groups:
            mid=statistics.median(x[0] for x in g)
            out.append({"low":min(x[0] for x in g)*.9975,"high":max(x[0] for x in g)*1.0025,"mid":mid,"touches":len(g),"last":max(x[1] for x in g)})
        return out
    return cluster(lows),cluster(highs)

def classify(m,daily,hourly,quarter,btc15,t,ctx):
    drows=[r for r in daily if r[0]+D<=t]
    hrows=[r for r in hourly if r[0]+H<=t]
    qrows=[r for r in quarter if r[0]+M15<=t]
    if len(drows)<25 or len(hrows)<8 or len(qrows)<100:return None,"history"
    # Strict actual 15m sequence for indicators and turnover.
    qby={r[0]:r for r in qrows};q=consecutive(qby,t,M15,4)
    if not q:return None,"15m_gap"
    hby={r[0]:r for r in hrows};hcut=(t//H)*H;h=consecutive(hby,hcut,H,6)
    if not h:return None,"1h_gap"
    p=q[-1][4]
    turnover=sum(r[6] for r in consecutive(qby,t,M15,96) or [])
    if turnover<TURNOVER_MIN:return None,"turnover_low"
    supports,resists=zones(drows,t,ctx)
    if not supports and not resists:return None,"no_daily_zone"
    support=sorted([z for z in supports if z["low"]<=p*1.015 and z["high"]>=p*.985],key=lambda z:abs(p-z["mid"]))[:2]
    resistance=sorted([z for z in resists if z["low"]<=p*1.015 and z["high"]>=p*.985],key=lambda z:abs(p-z["mid"]))[:2]
    last=q[-1];spread=last[2]-last[3]
    close_loc=(last[4]-last[3])/spread if spread>0 else 0
    lower=(min(last[1],last[4])-last[3])/spread if spread>0 else 0
    upper=(last[2]-max(last[1],last[4]))/spread if spread>0 else 0
    btc=consecutive({r[0]:r for r in btc15 if r[0]+M15<=t},t,M15,4)
    btc_ret=pct(btc[-1][4],btc[0][1]) if btc else None
    # Support reaction: 1h low probes the daily support band, closes recover above it,
    # and the final 15m candle confirms with a bullish close in its upper range.
    srow=None
    for z in support:
        probe=any(r[3]<=z["high"]*1.006 for r in h[-3:])
        recover=h[-1][4]>=z["mid"] and h[-1][4]>=h[-1][1]
        if probe and recover:srow=z;break
    support_ok=bool(srow and last[4]>last[1] and close_loc>=.65 and last[4]>=q[-2][4])
    # Resistance flip: completed 1h close above daily resistance, followed by 15m retest
    # that holds the former resistance band. No future bars are used.
    frow=None
    for z in resistance:
        crossed=any(r[4]>z["high"] for r in h[-4:-1]) and h[-1][3]<=z["high"]*1.006 and h[-1][4]>=z["mid"]
        if crossed:frow=z;break
    flip_ok=bool(frow and last[3]<=frow["high"]*1.006 and last[4]>=frow["mid"] and last[4]>last[1] and close_loc>=.65)
    if not support_ok and not flip_ok:return None,"no_reaction"
    kind="SUPPORT_BOUNCE" if support_ok else "RESISTANCE_FLIP"
    z=srow if support_ok else frow
    # Entry signal is only known after the last completed 15m candle; entry is next candle open.
    return dict(market=m,signal_ts=t,signal_time=ctx["iso"](t),kind=kind,reference_close=p,zone_low=z["low"],zone_high=z["high"],zone_mid=z["mid"],zone_touches=z["touches"],zone_last=ctx["iso"](z["last"]),distance_zone_pct=pct(p,z["mid"]),daily_bars=len(drows),hour_bars=len(hrows),quarter_bars=len(qrows),turnover24=turnover,wick_upper_pct=upper*100,wick_lower_pct=lower*100,close_location_pct=close_loc*100,hour_higher_low=min(r[3] for r in h[-3:])>min(r[3] for r in h[-6:-3]),hour_close_above_open=h[-1][4]>h[-1][1],btc_1h_pct=pct(h[-1][4],h[-2][4]) if len(h)>=2 else None,btc_relative_15m_pct=(pct(last[4],q[-4][1])-btc_ret) if btc_ret is not None else None),"candidate"

def evaluate_path(by,entry_ts,fee):
    entry=by.get(entry_ts)
    if not entry:return None
    out={"entry_price":entry[1]}
    for h in HORIZONS:
        path=[by.get(entry_ts+i*M15) for i in range(h*4)]
        if not all(path):out["h"+str(h)+"_complete"]=False;continue
        p=entry[1];q=path[-1][4]
        out["h"+str(h)+"_complete"]=True
        out["h"+str(h)+"_gross_pct"]=pct(q,p)
        out["h"+str(h)+"_net_pct"]=net(q,p,fee)
        out["h"+str(h)+"_mae_pct"]=min(0,pct(min(r[3] for r in path),p))
        out["h"+str(h)+"_mfe_pct"]=max(0,pct(max(r[2] for r in path),p))
        # Fixed +/-1% net bracket; if both touched in one 15m bar, stop first.
        sl=p*.99*(1+fee)/(1-fee);tp=p*1.01*(1+fee)/(1-fee)
        exitp=q;reason="time"
        for i,r in enumerate(path):
            if r[1]<=sl:exitp=r[1];reason="stop_gap";break
            if r[1]>=tp:exitp=tp;reason="target_gap";break
            if r[3]<=sl:exitp=sl;reason="stop";break
            if r[2]>=tp:exitp=tp;reason="target";break
        out["h"+str(h)+"_bracket_net_pct"]=net(exitp,p,fee)
        out["h"+str(h)+"_bracket_reason"]=reason
    return out

def summarize(trades):
    out=[]
    for kind in ("ALL","SUPPORT_BOUNCE","RESISTANCE_FLIP","EARLY","LATE"):
        for h in HORIZONS:
            a=[r for r in trades if (kind=="ALL" or r["kind"]==kind or kind=="EARLY" and r["period"]=="EARLY" or kind=="LATE" and r["period"]=="LATE") and r.get("h"+str(h)+"_complete")]
            vals=[r["h"+str(h)+"_net_pct"] for r in a]
            trim=sorted(vals)[:-max(1,math.ceil(len(vals)*.05))] if len(vals)>=2 else vals
            out.append(dict(group=kind,horizon_hours=h,trades=len(a),wins=sum(x>0 for x in vals),win_pct=100*sum(x>0 for x in vals)/len(vals) if vals else None,avg_net_pct=avg(vals),median_net_pct=statistics.median(vals) if vals else None,trim_top5_avg_pct=avg(trim),avg_mae_pct=avg([r["h"+str(h)+"_mae_pct"] for r in a]),avg_mfe_pct=avg([r["h"+str(h)+"_mfe_pct"] for r in a]),bracket_avg_net_pct=avg([r["h"+str(h)+"_bracket_net_pct"] for r in a]),stop_pct=100*sum(r["h"+str(h)+"_bracket_reason"].startswith("stop") for r in a)/len(a) if a else None))
    return out


def collect_mtf(m,unit,cut,earliest,ctx,repair_limit=2):
    """MTF-local candle collector; accepts either list rows or timestamp->row mappings."""
    step=unit*60
    pages=max(1,math.ceil((cut-earliest)/step/200))
    def normalize(raw):
        values=raw.values() if isinstance(raw,dict) else raw
        out={}
        for row in values:
            if not isinstance(row,(list,tuple)):
                raise TypeError("캔들 자료형 오류: "+type(row).__name__)
            if len(row)<7:
                raise ValueError("캔들 필드 부족: "+str(len(row)))
            if ctx["r131valid"](row):
                out[int(row[0])]=row
        return out
    raw=ctx["candles"](m,unit,cut,200,pages=pages)
    by=normalize(raw)
    missing_before=missing_after=repairs=0
    repair_errors=[]
    if by:
        lo=max(earliest,min(by))
        lo=cut-((cut-lo)//step)*step
        missing=[t for t in range(lo,cut,step) if t not in by]
        missing_before=len(missing)
        pending=set(missing)
        for _ in range(repair_limit):
            if not pending: break
            t=max(pending);end=min(cut,t+step)
            try:
                fixed=normalize(ctx["candles"](m,unit,end,200,latest=False))
                by.update({k:r for k,r in fixed.items() if k<cut and (cut-k)%step==0})
                repairs+=1
            except Exception as e:
                repair_errors.append(str(e))
            pending={k for k in pending if k<end-200*step}
        missing_after=sum(t not in by for t in range(lo,cut,step))
    ordered=sorted(by.values(),key=lambda r:r[0])
    return ordered,dict(bars=len(ordered),oldest_ts=min(by,default=None),missing_before=missing_before,
                        missing_after=missing_after,repaired=max(0,missing_before-missing_after),
                        repair_requests=repairs,repair_errors=" | ".join(repair_errors))

def run(ctx,days,size,fee):
    begin=time.monotonic();errors=[];coverage=[]
    try:
        end=int(ctx["now"]().timestamp());cut=end//M15*M15
        markets=sorted({x["market"] for x in ctx["api"]("market/all") if x["market"].startswith("KRW-") and x["market"]!="KRW-BTC" and x["market"][4:] not in ctx["STABLE"]})
        total=len(markets)
        if size<total:markets=[markets[i*total//size] for i in range(size)]
        start=cut-days*D;warm=start-130*D
        patch(phase="BTC 기준봉 및 데이터 수집",done=0,total=len(markets),universe=len(markets),cut=ctx["iso"](cut),start=ctx["iso"](start))
        btc15,_=collect_mtf("KRW-BTC",15,cut,start-30*D,ctx,repair_limit=2)
        trades=[];cool={}
        def fetch(m):
            d,dc=collect_mtf(m,1440,cut,warm,ctx,repair_limit=1)
            # Fetch the FULL requested backtest window, plus indicator warm-up.
            # The previous build fetched only a few days, leaving most historical
            # timestamps without 1h/15m candles and producing misleading gaps.
            h,hc=collect_mtf(m,60,cut,start-8*H,ctx,repair_limit=2)
            q,qc=collect_mtf(m,15,cut,start-26*H,ctx,repair_limit=4)
            return d,h,q,dc,hc,qc
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs={pool.submit(fetch,m):m for m in markets}
            for future in as_completed(jobs):
                m=jobs[future]
                try:
                    d,h,q,dc,hc,qc=future.result()
                    coverage.append(dict(market=m,daily_bars=len(d),hour_bars=len(h),quarter_bars=len(q),daily_status=dc.get("status"),hour_status=hc.get("status"),quarter_status=qc.get("status")))
                    db={r[0]:r for r in d};hb={r[0]:r for r in h};qb={r[0]:r for r in q}
                    # Evaluate every 15m close in the requested window; one signal per market per 4h.
                    for t in range(start,cut-(HORIZONS[-1]*H+M15),M15):
                        if t<cool.get(m,0):continue
                        z,why=classify(m,d,h,q,btc15,t,ctx)
                        if not z:continue
                        entry_ts=t+M15
                        outcome=evaluate_path(qb,entry_ts,fee)
                        if not outcome:continue
                        period="EARLY" if t<start+(days*2//3)*D else "LATE"
                        trades.append(dict(z,period=period,entry_ts=entry_ts,entry_time=ctx["iso"](entry_ts),fee_oneway_pct=fee*100,**outcome))
                        cool[m]=t+4*H
                except Exception as e:
                    errors.append(dict(market=m,error=str(e)))
                with LOCK:
                    STATE["done"]+=1
                    STATE["error_count"]=len(errors)
                    STATE["errors"]=errors[-20:]
        trades.sort(key=lambda r:(r["signal_ts"],r["market"]))
        summary=summarize(trades)
        meta=dict(record_type="settings",version=VERSION,days=days,sample_size=size,total_universe=total,markets_scanned=len(markets),turnover_min_krw=TURNOVER_MIN,fee_oneway_pct=fee*100,entry="next 15m candle open after confirmed 15m close",zone="daily 3-left/3-right confirmed swing pivot; cluster within 0.8%; band +/-0.25%",hour_confirmation="support probe/recovery or resistance break/retest using completed 1h bars",entry_confirmation="completed 15m bullish candle; close location >=65%",cooldown_hours=4,zero_slippage=True,elapsed_seconds=round(time.monotonic()-begin,1),notes="Research event study only; no live orders. Daily pivots require 3 later completed daily candles; no future leakage. Incomplete outcome paths excluded per horizon. Current KRW market list causes survivorship bias. 3e8 KRW rolling 24h turnover required. Fees are scenario assumptions; no slippage or queue simulation.")
        rows=[dict(record_type="trade",**r) for r in trades]
        summary_rows=[dict(record_type="summary",**r) for r in summary]
        cov=[dict(record_type="coverage",**r) for r in coverage]
        errs=[dict(record_type="error",**r) for r in errors]
        allrows=[dict(record_type="settings",**meta)]+summary_rows+rows+cov+errs
        fields=list(dict.fromkeys(k for r in allrows for k in r))
        buf=io.StringIO();w=csv.DictWriter(buf,fieldnames=fields);w.writeheader();w.writerows(allrows)
        name="BITHUMB_MTF_ZONE_V0_1_"+str(days)+"D_"+str(size)+"M_FEE"+str(int(fee*10000))+"_"+ctx["now"]().astimezone(ctx["KST"]).strftime("%Y%m%d%H%M")+".csv"
        patch(status="done",phase="완료",summary=summary,trades=trades,coverage=coverage,errors=errors,error_count=len(errors),csv_bytes=("\ufeff"+buf.getvalue()).encode(),csv_name=name,elapsed_seconds=round(time.monotonic()-begin,1),scan_id=str(time.time_ns()))
    except Exception as e:
        patch(status="error",phase="실패",errors=errors+[dict(error=str(e))],error_count=len(errors)+1)

def start(ctx,days,size,fee):
    with LOCK:
        if STATE["status"]=="running":return False
        STATE.clear();STATE.update(status="running",phase="준비",done=0,total=0,summary=[],trades=[],coverage=[],errors=[],error_count=0,scan_id=str(time.time_ns()))
    threading.Thread(target=run,args=(ctx,days,size,fee),daemon=True).start()
    return True

HTML=r"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BITHUMB MTF ZONE V0.1</title><style>*{box-sizing:border-box}[hidden]{display:none!important}body{max-width:1000px;margin:auto;padding:15px;background:#f5f7f6;color:#18231e;font:14px/1.5 system-ui}section{background:white;border:1px solid #dce5df;border-radius:14px;padding:14px;margin:12px 0}h1{font-size:22px}button,a,select{font:inherit;border:1px solid #d4e0d9;border-radius:8px;padding:10px;margin:3px;color:#176c4c;background:white;text-decoration:none}button{width:100%;background:#176c4c;color:white;font-weight:bold;padding:13px}button:disabled{opacity:.5}progress{width:100%;accent-color:#176c4c}small,.muted{color:#63736b;line-height:1.65}table{border-collapse:collapse;white-space:nowrap;width:100%;font-size:12px}td,th{border-bottom:1px solid #e2e8e4;padding:8px;text-align:right}td:first-child,th:first-child{text-align:left}.scroll{overflow:auto}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:9px}.card{border:1px solid #dce5df;border-radius:10px;padding:10px}.good{color:#16804f}.bad{color:#bd4c42}pre{white-space:pre-wrap}</style><h1>BITHUMB MTF ZONE V0.1</h1><p class="muted">일봉 지지·저항 구간 → 1시간봉 반응 → 15분봉 진입 검증 · 독립 연구판</p><a href="/live32">통합 스캐너</a><section><h2>과거 검증 설정</h2><p>기간 <select id="days"><option value="15">15일</option><option value="30">30일</option></select> 종목 <select id="size"><option value="40">40개</option><option value="80" selected>80개</option><option value="9999">전체</option></select></p><p>편도 수수료 <select id="fee"><option value="0.0004" selected>0.04% (왕복 0.08%)</option><option value="0.0025">0.25% (왕복 0.50%)</option></select></p><small>거래대금 24시간 3억원 이상 고정. 일봉 pivot은 좌우 3개 완료 일봉으로 확인된 뒤에만 사용. 1시간봉은 지지 반응 또는 저항 돌파 후 되돌림 지지. 15분봉은 양봉 및 종가 위치 65% 이상 확인 후 다음 15분봉 시가 진입. 4시간 동일 코인 재신호 제한. 1/2/4시간 종료, MAE/MFE, 순수익 +1/-1% 손절·익절 진단. 자동 주문 없음.</small><button id="go">MTF ZONE 백테스트 시작</button><p id="phase">대기</p><progress id="bar" max="1" value="0"></progress><p id="audit" class="muted"></p><pre id="errors"></pre></section><section id="out" hidden><h2>조건별 결과</h2><div class="scroll"><table id="tbl"></table></div><h2>신호별 상세</h2><div class="scroll"><table id="detail"></table></div><h2>데이터 수집 상태</h2><div class="scroll"><table id="coverage"></table></div><p><a id="csv">통합 CSV 다운로드</a></p><small>표본 수가 적으면 승률을 일반화하지 말 것. 최근 구간은 전체 기간의 마지막 1/3이며 별도 완전 독립 표본이 아님. 결과 누락은 해당 보유기간에서 제외. 수수료 외 슬리피지 미반영.</small></section><script>
const $=x=>document.getElementById(x);let loaded=null,busy=false;
function table(id,heads,rows){let t=$(id);t.replaceChildren();let h=t.createTHead().insertRow();for(let x of heads){let c=document.createElement('th');c.textContent=x;h.append(c)}let b=t.createTBody();for(let row of rows){let tr=b.insertRow();for(let x of row){let c=tr.insertCell();c.textContent=x??'—'}}}
function f(x){return typeof x==='number'?x.toFixed(2):'—'}
function render(d){table('tbl',['유형','보유시간','표본','승률','평균 순수익','중앙값','상위5% 제외 평균','평균 MAE','평균 MFE','±1% bracket 평균','손절률'],d.summary.map(x=>[x.group,x.horizon_hours+'h',x.trades,x.win_pct==null?'—':f(x.win_pct)+'%',f(x.avg_net_pct),f(x.median_net_pct),f(x.trim_top5_avg_pct),f(x.avg_mae_pct),f(x.avg_mfe_pct),f(x.bracket_avg_net_pct),f(x.stop_pct)+'%']));table('detail',['신호시각','종목','유형','구간','거래대금','지지/저항 중간값','구간거리','진입가','1h 순익','2h 순익','4h 순익'],d.trades.map(x=>[x.signal_time,x.market,x.kind,x.zone_low.toFixed(6)+'~'+x.zone_high.toFixed(6),Math.round(x.turnover24),f(x.zone_mid),f(x.distance_zone_pct)+'%',f(x.entry_price),f(x.h4_net_pct),f(x.h8_net_pct),f(x.h16_net_pct)]));table('coverage',['종목','일봉','1h봉','15m봉','일봉상태','1h상태','15m상태'],d.coverage.map(x=>[x.market,x.daily_bars,x.hour_bars,x.quarter_bars,x.daily_status,x.hour_status,x.quarter_status]));$('csv').href='/mtfzone01/csv?scan_id='+encodeURIComponent(d.scan_id)}
async function poll(){if(busy)return;busy=true;try{let s=await(await fetch('/mtfzone01/status',{cache:'no-store'})).json();$('go').disabled=s.status==='running';$('phase').textContent=s.phase+' · '+s.done+'/'+s.total;$('bar').max=Math.max(1,s.total);$('bar').value=s.done;$('audit').textContent='수집 '+(s.done||0)+'/'+(s.total||0)+' · 오류 '+(s.error_count||0)+' · '+(s.elapsed_seconds||'—')+'초';$('errors').textContent=(s.errors||[]).slice(0,10).map(x=>x.market+' '+x.error).join('\n');if(s.status==='running'){$('out').hidden=true;loaded=null}if(s.status==='done'&&loaded!==s.scan_id){let r=await(await fetch('/mtfzone01/results?scan_id='+encodeURIComponent(s.scan_id),{cache:'no-store'})).json();loaded=s.scan_id;render(r);$('out').hidden=false}}catch(e){$('phase').textContent='연결 오류: '+e.message;$('go').disabled=false}finally{busy=false}}
$('go').onclick=async()=>{try{$('go').disabled=true;let q=new URLSearchParams({days:$('days').value,size:$('size').value,fee:$('fee').value});let r=await fetch('/mtfzone01/start?'+q,{method:'POST'});if(!r.ok||!(await r.json()).started)throw Error('다른 연구가 실행 중이거나 설정 오류');loaded=null;await poll()}catch(e){$('phase').textContent=e.message;$('go').disabled=false}};
poll();setInterval(poll,2000);
</script></html>"""

def handle(handler,u,ctx,post=False):
    p=u.path
    if post and p=="/mtfzone01/start":
        q=parse_qs(u.query)
        try:
            days=int(q.get("days",["15"])[0]);size=int(q.get("size",["80"])[0]);fee=float(q.get("fee",["0.0004"])[0])
            if days not in (15,30) or size not in (40,80,9999) or fee not in (.0004,.0025):raise ValueError()
        except Exception:return handler.js({"error":"invalid settings"},400)
        return handler.js({"started":start(ctx,days,size,fee)})
    if post:return False
    if p=="/mtfzone01":return handler.send(HTML,"text/html; charset=utf-8")
    if p=="/mtfzone01/status":
        with LOCK:d={k:v for k,v in STATE.items() if k not in ("summary","trades","coverage","csv_bytes")}; d["errors"]=STATE.get("errors",[])[:20]
        return handler.js(d)
    if p=="/mtfzone01/results":
        q=parse_qs(u.query);scan=q.get("scan_id",[""])[0]
        with LOCK:
            if STATE["status"]!="done" or scan!=STATE.get("scan_id"):return handler.js({"error":"scan changed"},409)
            return handler.js(dict(scan_id=STATE["scan_id"],summary=STATE["summary"],trades=STATE["trades"],coverage=STATE["coverage"]))
    if p=="/mtfzone01/csv":
        q=parse_qs(u.query);scan=q.get("scan_id",[""])[0]
        with LOCK:
            if STATE["status"]!="done" or scan!=STATE.get("scan_id"):return handler.js({"error":"scan changed"},409)
            data=STATE["csv_bytes"];name=STATE["csv_name"]
        return handler.send(data,"text/csv; charset=utf-8",filename=name)
    return False
