"""RELATIVE STRENGTH V0.3 LIGHT: paired causal T415 candidate audit; no orders."""
import csv,io,math,statistics,threading,time
from concurrent.futures import ThreadPoolExecutor,as_completed
from urllib.parse import parse_qs
from market_cycle03 import collect,validmap,net,med
from datetime import datetime
from scalp_reverse09 import seq,exit_sim,metrics
from scalp_reverse12 import snapshot_at as base_snapshot
from bisect import bisect_left,bisect_right
import zlib
VERSION="BITHUMB RELATIVE STRENGTH V0.3 LIGHT"
H=3600;D=86400;S=14400
LOCK=threading.Lock()
STATE=dict(status="idle",phase="대기",done=0,total=0,summary=[],details=[],errors=[])
HORIZONS=(2,4,8)
FACTORS={"RS6":"6시간 상대강도","FLOW":"거래대금 비중 증가","BOTH":"두 조건 상위20% 동시 충족"}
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
            rr=seq(coins[m],t,13)
            if rr:past[m]=rr
            details.append(dict(record_type="liquidity_rank",ts=t,time=ctx["iso"](t),market=m,liquidity_rank=rank,turnover24_observed=liquidity[m],turnover24_bars=counts[m],past_complete=bool(rr)))
        n=len(past);br=seq(btc,t,7)
        z=dict(record_type="coverage_time",ts=t,time=ctx["iso"](t),eligible=eligible,rankable=len(liquidity),rankable_full24=sum(v==24 for v in counts.values()),liquidity_selected=len(ranked),liquidity_incomplete=sum(counts[m]<24 for m in ranked),valid=n,universe=len(markets),btc_complete=bool(br),usable=bool(br and len(ranked)==40 and n>=32))
        coverage.append(z)
        if not z["usable"]:continue
        # Common past-only cohort; RS6 remains relative to the liquid cohort median, as in V0.2.
        qnew={m:sum(r[6] for r in rr[-6:]) for m,rr in past.items()}
        qold={m:sum(r[6] for r in rr[-12:-6]) for m,rr in past.items()}
        tn=sum(qnew.values());to=sum(qold.values())
        six={m:pct(rr[-1][4],rr[-7][4]) for m,rr in past.items()}
        market6=statistics.median(six.values())
        regime="UP" if market6>0 else "DOWN" if market6<0 else "FLAT"
        z.update(market_ret6=market6,btc_ret6=pct(br[-1][4],br[-7][4]),regime=regime)
        fs={m:dict(RS6=six[m]-market6,FLOW=(qnew[m]/tn)/(qold[m]/to)-1) for m in past if tn>0 and to>0 and qold[m]>0}
        pool=sorted(fs)
        z["common_pool"]=len(pool)
        if len(pool)<max(20,math.ceil(.8*n)):
            z["usable"]=False
            z["reason"]="common_pool_short"
            continue
        k=max(1,len(pool)//5)
        rs=sorted(pool,key=lambda m:(-fs[m]["RS6"],m))
        fl=sorted(pool,key=lambda m:(-fs[m]["FLOW"],m))
        both=[m for m in rs[:k] if m in set(fl[:k])]
        groups={"RS6":rs[:k],"FLOW":fl[:k],"BOTH":both}
        z["intersection_n"]=len(both)
        outcomes={m:{h:future(coins[m],t,h) for h in HORIZONS} for m in pool}
        for factor,top in groups.items():
            rest=[m for m in pool if m not in top]
            for h in HORIZONS:
                ta=[outcomes[m][h] for m in top if outcomes[m][h] is not None]
                ra=[outcomes[m][h] for m in rest if outcomes[m][h] is not None]
                at=average(ta);ar=average(ra);am=average(ta+ra)
                usable=bool(top and rest and len(ta)>=math.ceil(.8*len(top)) and len(ra)>=math.ceil(.8*len(rest)))
                fee=lambda x,f:100*((1+x/100)*(1-f)/(1+f)-1)
                n08=[fee(x,.0004) for x in ta];n50=[fee(x,.0025) for x in ta]
                timeline.append(dict(record_type="timeline",ts=t,time=ctx["iso"](t),factor=factor,horizon=h,regime=regime,market_ret6=market6,top_n=len(top),rest_n=len(rest),top_valid=len(ta),rest_valid=len(ra),usable=usable,complete=bool(top and len(ta)==len(top) and len(ra)==len(rest)),
                    top_gross=at,rest_gross=ar,market_gross=am,excess_rest=at-ar if at is not None and ar is not None else None,excess_market=at-am if at is not None and am is not None else None,
                    top_net08=average(n08),top_net50=average(n50),median_net08=med(n08),median_net50=med(n50),
                    drop_best_net08=average(sorted(n08)[:-1]),drop_best_net50=average(sorted(n50)[:-1]),
                    top_positive_pct=100*sum(x>0 for x in n08)/len(n08) if n08 else None))
            for rank,m in enumerate(top,1):
                details.append(dict(record_type="detail",ts=t,time=ctx["iso"](t),market=m,factor=factor,rank=rank,rs6=fs[m]["RS6"],flow=fs[m]["FLOW"],rs_rank=rs.index(m)+1,flow_rank=fl.index(m)+1,rank_pool=len(pool),liquidity_rank=ranked.index(m)+1,turnover24_observed=liquidity[m],turnover6=qnew[m],regime=regime,**{"ret"+str(h)+"h":outcomes[m][h] for h in HORIZONS}))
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
                    robust=[r for r in vv if r["drop_best_net08"] is not None]
                    out.append(dict(record_type="summary",scope=scope,cohort=cohort,factor=factor,label=label,horizon=h,anchors=len(rr),valid_anchors=len(vv),
                        top_n=sum(r["top_n"] for r in rr),top_valid=sum(r["top_valid"] for r in rr),rest_n=sum(r["rest_n"] for r in rr),rest_valid=sum(r["rest_valid"] for r in rr),
                        top_gross=average([r["top_gross"] for r in vv]),rest_gross=average([r["rest_gross"] for r in vv]),market_gross=average([r["market_gross"] for r in vv]),
                        excess_rest=average(ex),excess_market=average([r["excess_market"] for r in vv]),median_excess=med(ex),outperform_pct=100*sum(x>0 for x in ex)/len(ex) if ex else None,
                        top_net08=average([r["top_net08"] for r in vv]),top_net50=average([r["top_net50"] for r in vv]),positive_anchor_pct=100*sum(r["top_net08"]>0 for r in vv)/len(vv) if vv else None,
                        signal_anchors=sum(r["top_n"]>0 for r in rr),median_anchor_net08=med([r["top_net08"] for r in vv]),median_anchor_net50=med([r["top_net50"] for r in vv]),
                        avg_within_anchor_median08=average([r["median_net08"] for r in vv]),avg_within_anchor_median50=average([r["median_net50"] for r in vv]),
                        drop_best_anchors=len(robust),drop_best_net08=average([r["drop_best_net08"] for r in robust]),drop_best_net50=average([r["drop_best_net50"] for r in robust])))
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
        patch(phase="과거 거래대금 상위40 → 3개 기준 비교")
        cvt,tl,details=analyze(coins,btc,markets,start,cut,ctx);summary=summarize(tl,start,cut)
        meta=dict(record_type="settings",version=VERSION,days=days,mode=mode,period=precision,universe=len(markets),total_universe=total,start=ctx["iso"](start),end=ctx["iso"](cut),raw_signals=len(cvt),selected_signals=sum(r["usable"] for r in cvt),elapsed_seconds=round(time.monotonic()-begin,1),
            notes="Research only. V0.3: fixed same dates and alphabetical sample as V0.2. 17d warmup, up to two actual candle repair requests per market. No synthetic bars. Observed preceding 24h turnover ranks top40 (incomplete lower bounds, not certified full-market ranks); 14d observed history. Require 32 of 40 with consecutive13 past hourly bars and BTC7; common pool valid for both factors >=80% and >=20. RS6 is 6h return minus liquid cohort median (not BTC); FLOW is recent6h share/prior6h share minus1. Each single factor selects top floor20%; BOTH is literal intersection, empty anchors retained, no forced entry. Compare with other members of same common pool. Future open-to-close 2/4/8h, no SL/TP, no orders. Covered 80% each side, COMPLETE all. Equal anchor weight. Stress removes best outcome within each anchor, excludes singleton anchors and reports denominator; diagnostic only, not tradable rule. Current market survivorship and missing bars remain. Net fee proxy 0.08/0.50%, zero slippage. Same reused periods, not independent validation")
        allrows=[meta]+summary+cvt+tl+details+coverage+errors
        fields=list(dict.fromkeys(k for r in allrows for k in r));buf=io.StringIO();w=csv.DictWriter(buf,fieldnames=fields);w.writeheader();w.writerows(allrows)
        name="BITHUMB_RELATIVE_STRENGTH_V0_3_LIGHT_"+str(days)+"D_"+mode.upper()+"_"+precision.upper()+"_"+ctx["now"]().astimezone(ctx["KST"]).strftime("%Y%m%d%H%M")+".csv"
        patch(status="done",phase="완료",summary=summary,meta=meta,errors=errors,error_count=len(errors),csv_bytes=("\ufeff"+buf.getvalue()).encode(),csv_name=name,elapsed=round(time.monotonic()-begin,1))
    except Exception as e:patch(status="error",phase="실패",errors=[dict(error=repr(e))],error_count=1)
def start(ctx,days,mode,precision):
    with LOCK:
        if STATE["status"]=="running":return False
        STATE.clear();STATE.update(status="running",phase="준비",done=0,total=0,summary=[],errors=[],error_count=0,scan_id=str(time.time_ns()))
    threading.Thread(target=run,args=(ctx,days,mode,precision),daemon=True).start();return True
HTML=r"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BITHUMB RELATIVE STRENGTH V0.3 LIGHT</title><style>
*{box-sizing:border-box}[hidden]{display:none!important}body{max-width:900px;margin:auto;padding:14px;background:#f5f8f7;color:#172a23;font:14px/1.6 system-ui}section{background:white;border:1px solid #d7e3dd;border-radius:12px;margin:12px 0;padding:14px}h1{font-size:23px}h2{font-size:17px}small{display:block;color:#53645d}button,a,select{font:inherit;border:1px solid #a8bfb3;border-radius:8px;padding:10px;background:white;color:#176345;text-decoration:none;display:inline-block;margin:4px 0}button{background:#176345;color:white;width:100%}button:disabled{opacity:.5}progress{width:100%}pre{white-space:pre-wrap;color:#b33b39}.scroll{overflow:auto}table{border-collapse:collapse;white-space:nowrap;width:100%;font-size:12px}td,th{padding:7px;border-bottom:1px solid #ddd;text-align:right}td:first-child,th:first-child{text-align:left}</style>
<h1>BITHUMB RELATIVE STRENGTH V0.3 LIGHT</h1><small>과거 거래대금 상위40 · 종목 선별력 연구 · 자동 주문 없음</small><a href="/live29">← 통합 LIVE</a>
<section><label>기간 <select id="days"><option value="15">15일</option><option value="30" selected>30일</option><option value="90">90일</option></select></label> <label>대상 <select id="mode"><option value="sample">80종목</option><option value="all">전체 KRW 알트</option></select></label> <label>기간 구분 <select id="precision"><option value="holdout">이전 (9/1 이전)</option><option value="recent">최근 (11/30 이전)</option></select></label><button id="go">상대강도 검증 시작</button><p id="phase">대기</p><progress id="bar" max="1" value="0"></progress><p id="info"></p><pre id="errors"></pre><small>하루 3시점, 실제 봉 재요청 최대 2회, 과거 24h 관측 거래대금 상위40 고정. 그중 연속13봉을 충족한 32종목 이상에서 2개 지표 단독 및 상위20% 교집합 비교. 80종목은 표본 내 순위. 누락 거래대금은 미관측이므로 정확한 전체시장 순위는 아님.</small></section>
<section><h2>종목 선별력 비교</h2><label>구간 <select id="scope"><option>ALL</option><option>EARLY</option><option>LATE</option><option>UP</option><option>DOWN</option></select></label> <label>경과 <select id="h"><option value="2">2h</option><option value="4" selected>4h</option><option value="8">8h</option></select></label><label>데이터 <select id="fee"><option value="COVERED">양쪽 80% 이상</option><option value="COMPLETE">100% 완전</option></select></label><div class="scroll"><table id="summary"></table></div><p id="groups"></p><small>초과수익은 상위 20% 평균 - 나머지 평균, 시점 동일 가중. 순수익은 왕복 0.08/0.50% 수수료 가정, 익절/손절 없는 가격 관찰이며 실제 거래 백테스트가 아님. UP/DOWN은 선별 직전 6h 유효 유동성 종목군 중앙값 방향. 데이터가 부족하면 해당 시점 제외. CSV에 거래대금 순위·관측봉 개수·데이터 누락·시점별 수익률 기록.</small><a id="csv" hidden>전체 CSV 받기</a></section>
<script>
const $=x=>document.getElementById(x);let data=[],loaded=null,busy=false,starting=false;
const f=v=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(2):'—';
function table(id,heads,rows){let h=$(id);h.replaceChildren();for(let [i,r] of [heads,...rows].entries()){let tr=document.createElement('tr');for(let v of r){let c=document.createElement(i?'td':'th');c.textContent=v??'—';tr.append(c)}h.append(tr)}}
function draw(){let s=$('scope').value,h=Number($('h').value),co=$('fee').value;let rs=data.filter(r=>r.scope===s&&r.horizon===h&&r.cohort===co);table('summary',['선별 기준','유효/전체 시점','상위 수익%','나머지%','초과%p','시장 대비%p','우위 시점%','순0.08%','순0.50%','중앙값0.08%','최고1개 제외0.08%','최고1개 제외0.50%','제외검증 시점','신호 시점','상위 유효/전체'],rs.map(r=>[r.label,r.valid_anchors+'/'+r.anchors,f(r.top_gross),f(r.rest_gross),f(r.excess_rest),f(r.excess_market),f(r.outperform_pct),f(r.top_net08),f(r.top_net50),f(r.median_anchor_net08),f(r.drop_best_net08),f(r.drop_best_net50),r.drop_best_anchors,r.signal_anchors,r.top_valid+'/'+r.top_n]));$('groups').textContent='최고 수익 1종목 제외는 시점별 스트레스 검사이며, 1종목만 선택된 시점은 제외. RS6는 BTC가 아닌 유동성 코호트 중앙값 대비.'}
$('scope').onchange=$('h').onchange=$('fee').onchange=draw;
function opts(){$('mode').options[1].disabled=$('days').value==='90';if($('mode').options[1].disabled)$('mode').value='sample'}
$('days').onchange=opts;opts();
async function poll(){if(busy||starting)return;busy=true;try{let r=await fetch('/relstrength03/status',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);let s=await r.json();$('go').disabled=$('days').disabled=$('mode').disabled=$('precision').disabled=s.status==='running';$('phase').textContent=s.phase+' '+s.done+'/'+s.total;$('bar').max=Math.max(1,s.total);$('bar').value=s.done;$('info').textContent=s.universe?'대상 '+s.universe+' · 오류 '+(s.error_count||0)+' · '+(s.elapsed??'—')+'초':'';$('errors').textContent=(s.error_preview||[]).map(e=>(e.market||'')+' '+e.error).join('\n');if(s.status==='done'&&loaded!==s.scan_id){let rr=await fetch('/relstrength03/results',{cache:'no-store'});if(!rr.ok)throw Error('결과 HTTP '+rr.status);let d=await rr.json();if(d.scan_id!==s.scan_id)return;loaded=s.scan_id;data=d.summary;draw();$('csv').href='/relstrength03/csv?scan_id='+encodeURIComponent(loaded);$('csv').hidden=false;$('info').textContent+=' · '+d.meta.start+' ~ '+d.meta.end+' · 유효 검증 시점 '+d.meta.selected_signals+'/'+d.meta.raw_signals}}catch(e){$('phase').textContent='연결 오류: '+e.message}finally{busy=false}}
$('go').onclick=async()=>{if(starting||busy)return;starting=true;$('go').disabled=true;try{let r=await fetch('/relstrength03/start?mode='+$('mode').value+'&days='+$('days').value+'&precision='+$('precision').value,{method:'POST'});if(!r.ok||!(await r.json()).started)throw Error('검색 실행 중');loaded=null;$('csv').hidden=true;$('summary').replaceChildren()}catch(e){$('phase').textContent=e.message}finally{starting=false;poll()}};poll();setInterval(poll,2000);
</script></html>"""
def handle(h,u,ctx,post=False):
    p=u.path
    if not(p=="/relstrength03" or p.startswith("/relstrength03/")):return False
    q=parse_qs(u.query)
    if post and p=="/relstrength03/start":
        mode=q.get("mode",["sample"])[0];days=q.get("days",["30"])[0];precision=q.get("precision",["holdout"])[0]
        if precision not in ("holdout","recent") or mode not in ("all","sample") or days not in ("15","30","90") or (days=="90" and mode=="all"):h.js({"error":"invalid options"},400)
        else:h.js({"started":start(ctx,int(days),mode,precision)})
    elif not post and p=="/relstrength03":h.send(HTML,"text/html; charset=utf-8")
    elif not post and p=="/relstrength03/status":
        with LOCK:
            d={k:v for k,v in STATE.items() if k not in ("summary","details","errors","csv_bytes","meta")};d["error_preview"]=STATE["errors"][:8]
        h.js(d)
    elif not post and p=="/relstrength03/results":
        with LOCK:d=dict(scan_id=STATE.get("scan_id"),summary=STATE["summary"],meta=STATE.get("meta",{}))
        h.js(d)
    elif not post and p=="/relstrength03/csv":
        with LOCK:
            ok=STATE["status"]=="done" and q.get("scan_id",[""])[0]==STATE.get("scan_id");b=STATE.get("csv_bytes");name=STATE.get("csv_name")
        if not ok or not b:h.js({"error":"scan again"},409)
        else:h.send(b,"text/csv; charset=utf-8",filename=name)
    else:h.js({"error":"not found"},404)
    return True
