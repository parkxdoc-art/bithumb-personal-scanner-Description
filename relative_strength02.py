"""RELATIVE STRENGTH V0.2 LIGHT: paired causal T415 candidate audit; no orders."""
import csv,io,math,statistics,threading,time
from concurrent.futures import ThreadPoolExecutor,as_completed
from urllib.parse import parse_qs
from market_cycle03 import collect,validmap,net,med
from datetime import datetime
from scalp_reverse09 import seq,exit_sim,metrics
from scalp_reverse12 import snapshot_at as base_snapshot
from bisect import bisect_left,bisect_right
import zlib
VERSION="BITHUMB RELATIVE STRENGTH V0.2 LIGHT"
H=3600;D=86400;S=14400
LOCK=threading.Lock()
STATE=dict(status="idle",phase="대기",done=0,total=0,summary=[],details=[],errors=[])
HORIZONS=(1,2,4,8)
FACTORS={"RS6":"6시간 상대강도","FLOW":"거래대금 비중 증가","PERSIST":"24시간 상대강세 지속","DEFENSE":"BTC 하락 방어","RECOVERY":"시장 상승 반응"}
def patch(**kw):
    with LOCK:STATE.update(kw)
def pct(a,b):return 100*(a/b-1) if b>0 else None
def average(xs):return statistics.fmean(xs) if xs else None
def future(by,t,h):
    rr=seq(by,t+h*H,h)
    if not rr:return None
    return pct(rr[-1][4],rr[0][1])
def analyze(coins,btc,markets,start,cut,ctx):
    coverage=[];timeline=[];details=[];oldest={m:min(by) for m,by in coins.items() if by}
    for t in range(start,cut,8*H):
        if t+8*H>cut:continue
        # Rank by observed preceding 24h turnover; missing bars are not invented.
        # An incomplete sum is a lower bound, so this is not certified full-market ranking.
        liquidity={};counts={};eligible=sum(v+H<=t-14*D for v in oldest.values())
        for m,by in coins.items():
            if m not in oldest or oldest[m]+H>t-14*D:continue
            rr=[by[k] for k in range(t-24*H,t,H) if k in by]
            if not rr:continue
            q=sum(r[6] for r in rr)
            if q<=0:continue
            liquidity[m]=q;counts[m]=len(rr)
        ranked=sorted(liquidity,key=lambda m:(-liquidity[m],m))[:40]
        past={}
        for rank,m in enumerate(ranked,1):
            rr=seq(coins[m],t,25)
            if rr:past[m]=rr
            details.append(dict(record_type="liquidity_rank",ts=t,time=ctx["iso"](t),market=m,liquidity_rank=rank,turnover24_observed=liquidity[m],turnover24_bars=counts[m],past_complete=bool(rr)))
        n=len(past);br=seq(btc,t,25)
        z=dict(record_type="coverage_time",ts=t,time=ctx["iso"](t),eligible=eligible,rankable=len(liquidity),rankable_full24=sum(v==24 for v in counts.values()),liquidity_selected=len(ranked),liquidity_incomplete=sum(counts[m]<24 for m in ranked),valid=n,universe=len(markets),btc_complete=bool(br),usable=bool(br and len(ranked)==40 and n>=32))
        coverage.append(z)
        if not z["usable"]:continue
        # All cross-sectional features and rank membership are fixed before entry.
        rets={m:[pct(q[4],p[4]) for p,q in zip(rr,rr[1:])] for m,rr in past.items()}
        bench=[statistics.median([v[i] for v in rets.values()]) for i in range(24)]
        brs=[pct(q[4],p[4]) for p,q in zip(br,br[1:])]
        down=[i for i,x in enumerate(brs) if x<0]
        up=[i for i,x in enumerate(bench) if x>0]
        qnew={m:sum(r[6] for r in rr[-6:]) for m,rr in past.items()}
        qold={m:sum(r[6] for r in rr[-12:-6]) for m,rr in past.items()}
        tn=sum(qnew.values());to=sum(qold.values())
        six={m:pct(rr[-1][4],rr[-7][4]) for m,rr in past.items()}
        market6=statistics.median(six.values())
        regime="UP" if market6>0 else "DOWN" if market6<0 else "FLAT"
        z.update(market_ret6=market6,btc_ret6=pct(br[-1][4],br[-7][4]),regime=regime,btc_down_hours=len(down),market_up_hours=len(up))
        fs={}
        for m,rr in past.items():
            rel=[x-y for x,y in zip(rets[m],bench)]
            fs[m]=dict(RS6=six[m]-market6,FLOW=(qnew[m]/tn)/(qold[m]/to)-1 if tn>0 and to>0 and qold[m]>0 else None,
                PERSIST=100*sum(x>0 for x in rel)/24,DEFENSE=average([rets[m][i]-brs[i] for i in down]) if len(down)>=3 else None,
                RECOVERY=average([rel[i] for i in up]) if len(up)>=3 else None)
        outcomes={m:{h:future(coins[m],t,h) for h in HORIZONS} for m in past}
        # Per-factor comparison uses same past-eligible pool, then fixes top quintile.
        for factor in FACTORS:
            pool=[m for m in past if fs[m][factor] is not None]
            if len(pool)<max(20,math.ceil(.8*n)):continue
            pool.sort(key=lambda m:(-fs[m][factor],m))
            k=max(1,len(pool)//5);top=pool[:k];rest=pool[k:]
            for h in HORIZONS:
                ta=[outcomes[m][h] for m in top if outcomes[m][h] is not None]
                ra=[outcomes[m][h] for m in rest if outcomes[m][h] is not None]
                at=average(ta);ar=average(ra);am=average(ta+ra)
                usable=len(ta)>=math.ceil(.8*len(top)) and len(ra)>=math.ceil(.8*len(rest))
                timeline.append(dict(record_type="timeline",ts=t,time=ctx["iso"](t),factor=factor,horizon=h,regime=regime,market_ret6=market6,top_n=len(top),rest_n=len(rest),top_valid=len(ta),rest_valid=len(ra),usable=usable,complete=len(ta)==len(top) and len(ra)==len(rest),
                    top_gross=at,rest_gross=ar,market_gross=am,excess_rest=at-ar if at is not None and ar is not None else None,excess_market=at-am if at is not None and am is not None else None,
                    top_net08=average([100*((1+x/100)*(1-.0004)/(1+.0004)-1) for x in ta]),top_net50=average([100*((1+x/100)*(1-.0025)/(1+.0025)-1) for x in ta]),
                    top_positive_pct=100*sum(x>0 for x in ta)/len(ta) if ta else None))
            # Retain rank and missing outcomes for audit, not hindsight substitution.
            for rank,m in enumerate(pool,1):
                if rank<=k:
                    details.append(dict(record_type="detail",ts=t,time=ctx["iso"](t),market=m,factor=factor,rank=rank,score=fs[m][factor],rank_pool=len(pool),liquidity_rank=ranked.index(m)+1,turnover24_observed=liquidity[m],turnover6=qnew[m],regime=regime,**{"ret"+str(h)+"h":outcomes[m][h] for h in HORIZONS}))
    return coverage,timeline,details
def summarize(timeline,start,cut):
    out=[];split=start+(cut-start)//2
    for scope in ("ALL","EARLY","LATE","UP","DOWN"):
        for factor,label in FACTORS.items():
            for h in HORIZONS:
                rr=[r for r in timeline if r["factor"]==factor and r["horizon"]==h and (scope=="ALL" or scope=="EARLY" and r["ts"]<split or scope=="LATE" and r["ts"]>=split or scope in ("UP","DOWN") and r["regime"]==scope)]
                for cohort in ("COVERED","COMPLETE"):
                    vv=[r for r in rr if r["usable"] and (cohort=="COVERED" or r["complete"])]
                    ex=[r["excess_rest"] for r in vv]
                    out.append(dict(record_type="summary",scope=scope,cohort=cohort,factor=factor,label=label,horizon=h,anchors=len(rr),valid_anchors=len(vv),
                        top_n=sum(r["top_n"] for r in rr),top_valid=sum(r["top_valid"] for r in rr),rest_n=sum(r["rest_n"] for r in rr),rest_valid=sum(r["rest_valid"] for r in rr),
                        top_gross=average([r["top_gross"] for r in vv]),rest_gross=average([r["rest_gross"] for r in vv]),market_gross=average([r["market_gross"] for r in vv]),
                        excess_rest=average(ex),excess_market=average([r["excess_market"] for r in vv]),median_excess=med(ex),outperform_pct=100*sum(x>0 for x in ex)/len(ex) if ex else None,
                        top_net08=average([r["top_net08"] for r in vv]),top_net50=average([r["top_net50"] for r in vv]),positive_anchor_pct=100*sum(r["top_net08"]>0 for r in vv)/len(vv) if vv else None))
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
        btc,bc=collect("KRW-BTC",60,cut,start-15*D,ctx,repair_limit=0)
        coins={};coverage=[dict(record_type="coverage",market="KRW-BTC",**bc)];errors=[]
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs={pool.submit(collect,m,60,cut,start-15*D,ctx,repair_limit=0):m for m in markets}
            for f in as_completed(jobs):
                m=jobs[f]
                try:by,cv=f.result();coins[m]=by;coverage.append(dict(record_type="coverage",market=m,**cv))
                except Exception as e:errors.append(dict(record_type="error",market=m,error=repr(e)))
                with LOCK:STATE["done"]+=1;STATE["error_count"]=len(errors)
        patch(phase="과거 거래대금 상위40 → 5개 기준 비교")
        cvt,tl,details=analyze(coins,btc,markets,start,cut,ctx);summary=summarize(tl,start,cut)
        meta=dict(record_type="settings",version=VERSION,days=days,mode=mode,period=precision,universe=len(markets),total_universe=total,start=ctx["iso"](start),end=ctx["iso"](cut),raw_signals=len(cvt),selected_signals=sum(r["usable"] for r in cvt),elapsed_seconds=round(time.monotonic()-begin,1),
            notes="Research only, no buy rule. V0.2: anchors 00/08/16 KST nonoverlapping 8h. Current KRW alt universe excluding stablecoins/BTC; SAMPLE means systematic alphabetical80, ALL scans current universe. Require 14d observed history. Rank by observed turnover sum over preceding24h (missing bars NOT filled; incomplete sums are lower bounds, not certified exact historical whole-market ranks). Fix top40 without replacement before evaluating factors; require at least32 of40 with consecutive25 past hourly bars and complete BTC25. Report all selected liquidity ranks, observed bar counts, ranked universe coverage. Median benchmarks and turnover shares are within complete liquid cohort, not whole KRW market. Five V0.1 factors unchanged: 6h return minus cohort median; recent6h share/prior6h share minus1; past24 hourly outperformance frequency; relative to BTC on negative BTC hours (>=3); relative to cohort median on positive median hours (>=3). Factor pool >=80% of complete liquid cohort and >=20; fixed top floor20% alphabetical ties. Future from anchor open through 1/2/4/8h close, actual consecutive bars required. Covered >=80% future data separately in top/rest; COMPLETE 100%. No future-based rank replacements. Equal weight by anchor. Net08/50 fee proxy, no SL/TP, no portfolio, no slippage, no orders. Current listing survivorship, incomplete turnover and selection bias remain. Holdout and recent periods reused from prior research.")
        allrows=[meta]+summary+cvt+tl+details+coverage+errors
        fields=list(dict.fromkeys(k for r in allrows for k in r));buf=io.StringIO();w=csv.DictWriter(buf,fieldnames=fields);w.writeheader();w.writerows(allrows)
        name="BITHUMB_RELATIVE_STRENGTH_V0_2_LIGHT_"+str(days)+"D_"+mode.upper()+"_"+precision.upper()+"_"+ctx["now"]().astimezone(ctx["KST"]).strftime("%Y%m%d%H%M")+".csv"
        patch(status="done",phase="완료",summary=summary,meta=meta,errors=errors,error_count=len(errors),csv_bytes=("\ufeff"+buf.getvalue()).encode(),csv_name=name,elapsed=round(time.monotonic()-begin,1))
    except Exception as e:patch(status="error",phase="실패",errors=[dict(error=repr(e))],error_count=1)
def start(ctx,days,mode,precision):
    with LOCK:
        if STATE["status"]=="running":return False
        STATE.clear();STATE.update(status="running",phase="준비",done=0,total=0,summary=[],errors=[],error_count=0,scan_id=str(time.time_ns()))
    threading.Thread(target=run,args=(ctx,days,mode,precision),daemon=True).start();return True
HTML=r"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BITHUMB RELATIVE STRENGTH V0.2 LIGHT</title><style>
*{box-sizing:border-box}[hidden]{display:none!important}body{max-width:900px;margin:auto;padding:14px;background:#f5f8f7;color:#172a23;font:14px/1.6 system-ui}section{background:white;border:1px solid #d7e3dd;border-radius:12px;margin:12px 0;padding:14px}h1{font-size:23px}h2{font-size:17px}small{display:block;color:#53645d}button,a,select{font:inherit;border:1px solid #a8bfb3;border-radius:8px;padding:10px;background:white;color:#176345;text-decoration:none;display:inline-block;margin:4px 0}button{background:#176345;color:white;width:100%}button:disabled{opacity:.5}progress{width:100%}pre{white-space:pre-wrap;color:#b33b39}.scroll{overflow:auto}table{border-collapse:collapse;white-space:nowrap;width:100%;font-size:12px}td,th{padding:7px;border-bottom:1px solid #ddd;text-align:right}td:first-child,th:first-child{text-align:left}</style>
<h1>BITHUMB RELATIVE STRENGTH V0.2 LIGHT</h1><small>과거 거래대금 상위40 · 종목 선별력 연구 · 자동 주문 없음</small><a href="/live29">← 통합 LIVE</a>
<section><label>기간 <select id="days"><option value="15">15일</option><option value="30" selected>30일</option><option value="90">90일</option></select></label> <label>대상 <select id="mode"><option value="sample">80종목</option><option value="all">전체 KRW 알트</option></select></label> <label>기간 구분 <select id="precision"><option value="holdout">이전 (9/1 이전)</option><option value="recent">최근 (11/30 이전)</option></select></label><button id="go">상대강도 검증 시작</button><p id="phase">대기</p><progress id="bar" max="1" value="0"></progress><p id="info"></p><pre id="errors"></pre><small>하루 3시점, 과거 24h 관측 거래대금 상위40 고정. 그중 연속25봉을 충족한 32종목 이상에서 5개 기준별 상위20% 비교. 80종목은 표본 내 순위. 누락 거래대금은 미관측이므로 정확한 전체시장 순위는 아님.</small></section>
<section><h2>종목 선별력 비교</h2><label>구간 <select id="scope"><option>ALL</option><option>EARLY</option><option>LATE</option><option>UP</option><option>DOWN</option></select></label> <label>경과 <select id="h"><option value="1">1h</option><option value="2">2h</option><option value="4" selected>4h</option><option value="8">8h</option></select></label><label>데이터 <select id="fee"><option value="COVERED">양쪽 80% 이상</option><option value="COMPLETE">100% 완전</option></select></label><div class="scroll"><table id="summary"></table></div><p id="groups"></p><small>초과수익은 상위 20% 평균 - 나머지 평균, 시점 동일 가중. 순수익은 왕복 0.08/0.50% 수수료 가정, 익절/손절 없는 가격 관찰이며 실제 거래 백테스트가 아님. UP/DOWN은 선별 직전 6h 유효 유동성 종목군 중앙값 방향. 데이터가 부족하면 해당 시점 제외. CSV에 거래대금 순위·관측봉 개수·데이터 누락·시점별 수익률 기록.</small><a id="csv" hidden>전체 CSV 받기</a></section>
<script>
const $=x=>document.getElementById(x);let data=[],loaded=null,busy=false,starting=false;
const f=v=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(2):'—';
function table(id,heads,rows){let h=$(id);h.replaceChildren();for(let [i,r] of [heads,...rows].entries()){let tr=document.createElement('tr');for(let v of r){let c=document.createElement(i?'td':'th');c.textContent=v??'—';tr.append(c)}h.append(tr)}}
function draw(){let s=$('scope').value,h=Number($('h').value),co=$('fee').value;let rs=data.filter(r=>r.scope===s&&r.horizon===h&&r.cohort===co);table('summary',['선별 기준','유효/전체 시점','상위 수익%','나머지%','초과%p','시장 대비%p','우위 시점%','순0.08%','순0.50%','상위 유효/전체'],rs.map(r=>[r.label,r.valid_anchors+'/'+r.anchors,f(r.top_gross),f(r.rest_gross),f(r.excess_rest),f(r.excess_market),f(r.outperform_pct),f(r.top_net08),f(r.top_net50),r.top_valid+'/'+r.top_n]));$('groups').textContent='양수 초과수익이 기간별·시장 상태별 반복되는지 확인'}
$('scope').onchange=$('h').onchange=$('fee').onchange=draw;
function opts(){$('mode').options[1].disabled=$('days').value==='90';if($('mode').options[1].disabled)$('mode').value='sample'}
$('days').onchange=opts;opts();
async function poll(){if(busy||starting)return;busy=true;try{let r=await fetch('/relstrength02/status',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);let s=await r.json();$('go').disabled=$('days').disabled=$('mode').disabled=$('precision').disabled=s.status==='running';$('phase').textContent=s.phase+' '+s.done+'/'+s.total;$('bar').max=Math.max(1,s.total);$('bar').value=s.done;$('info').textContent=s.universe?'대상 '+s.universe+' · 오류 '+(s.error_count||0)+' · '+(s.elapsed??'—')+'초':'';$('errors').textContent=(s.error_preview||[]).map(e=>(e.market||'')+' '+e.error).join('\n');if(s.status==='done'&&loaded!==s.scan_id){let rr=await fetch('/relstrength02/results',{cache:'no-store'});if(!rr.ok)throw Error('결과 HTTP '+rr.status);let d=await rr.json();if(d.scan_id!==s.scan_id)return;loaded=s.scan_id;data=d.summary;draw();$('csv').href='/relstrength02/csv?scan_id='+encodeURIComponent(loaded);$('csv').hidden=false;$('info').textContent+=' · '+d.meta.start+' ~ '+d.meta.end+' · 상위40 검증 시점 '+d.meta.selected_signals+'/'+d.meta.raw_signals}}catch(e){$('phase').textContent='연결 오류: '+e.message}finally{busy=false}}
$('go').onclick=async()=>{if(starting||busy)return;starting=true;$('go').disabled=true;try{let r=await fetch('/relstrength02/start?mode='+$('mode').value+'&days='+$('days').value+'&precision='+$('precision').value,{method:'POST'});if(!r.ok||!(await r.json()).started)throw Error('검색 실행 중');loaded=null;$('csv').hidden=true;$('summary').replaceChildren()}catch(e){$('phase').textContent=e.message}finally{starting=false;poll()}};poll();setInterval(poll,2000);
</script></html>"""
def handle(h,u,ctx,post=False):
    p=u.path
    if not(p=="/relstrength02" or p.startswith("/relstrength02/")):return False
    q=parse_qs(u.query)
    if post and p=="/relstrength02/start":
        mode=q.get("mode",["sample"])[0];days=q.get("days",["30"])[0];precision=q.get("precision",["holdout"])[0]
        if precision not in ("holdout","recent") or mode not in ("all","sample") or days not in ("15","30","90") or (days=="90" and mode=="all"):h.js({"error":"invalid options"},400)
        else:h.js({"started":start(ctx,int(days),mode,precision)})
    elif not post and p=="/relstrength02":h.send(HTML,"text/html; charset=utf-8")
    elif not post and p=="/relstrength02/status":
        with LOCK:
            d={k:v for k,v in STATE.items() if k not in ("summary","details","errors","csv_bytes","meta")};d["error_preview"]=STATE["errors"][:8]
        h.js(d)
    elif not post and p=="/relstrength02/results":
        with LOCK:d=dict(scan_id=STATE.get("scan_id"),summary=STATE["summary"],meta=STATE.get("meta",{}))
        h.js(d)
    elif not post and p=="/relstrength02/csv":
        with LOCK:
            ok=STATE["status"]=="done" and q.get("scan_id",[""])[0]==STATE.get("scan_id");b=STATE.get("csv_bytes");name=STATE.get("csv_name")
        if not ok or not b:h.js({"error":"scan again"},409)
        else:h.send(b,"text/csv; charset=utf-8",filename=name)
    else:h.js({"error":"not found"},404)
    return True
