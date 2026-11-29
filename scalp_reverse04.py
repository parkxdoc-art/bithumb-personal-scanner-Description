"""SCALP REVERSE V0.4 LIGHT: paired causal T415 candidate audit; no orders."""
import csv,io,math,statistics,threading,time
from concurrent.futures import ThreadPoolExecutor,as_completed
from urllib.parse import parse_qs
from market_cycle03 import collect,validmap,net,med
VERSION="BITHUMB SCALP REVERSE V0.4 LIGHT"
H=3600;D=86400;S=14400
LOCK=threading.Lock()
STATE=dict(status="idle",phase="대기",done=0,total=0,summary=[],details=[],errors=[])
LABELS={"BASE":"기존 BUY","B2":"꼬리 60% / 돌파 2%","C2":"꼬리 70% / 돌파 2%","C1":"꼬리 70% / 돌파 1%"}
def patch(**kw):
    with LOCK:STATE.update(kw)
def pct(a,b):return 100*(a/b-1)
def seq(by,t,n,step=H):
    rr=[by.get(k) for k in range(t-n*step,t,step)]
    return rr if all(r is not None for r in rr) else None
def shape(r):
    if r is None:return None
    o,h,l,c=r[1:5];span=h-l
    if span<=0 or 100*span/o<.3:
        return dict(doji=False,wick=False,dragon=False,grave=False,body=None,lower=None,upper=None,loc=None)
    body=abs(c-o)/span;lower=(min(o,c)-l)/span;upper=(h-max(o,c))/span;loc=(c-l)/span
    return dict(doji=body<=.10,wick=lower>=.50 and lower>=2*body and loc>=.65,
        dragon=body<=.10 and lower>=.60 and upper<=.15,
        grave=body<=.10 and upper>=.60 and lower<=.15,body=body,lower=lower,upper=upper,loc=loc)
def setup_cached(by,b,ctx):
    why,s=ctx["trend21setup"](by,b,S)
    if not s:return None
    four=seq(by,b,3,S)
    w=max((shape(r)["lower"] for r in four if shape(r)["wick"]),default=0.) if four else None
    return s,w
def first_confirm(raw,t):
    rr=seq(raw,t,4)
    if not rr:return None
    last=rr[-1];avg=statistics.fmean(r[5] for r in rr[:-1])
    return bool(avg>0 and last[4]>last[1] and last[4]>rr[-2][2] and last[5]/avg>=1.2)
def outcome(raw,t,cut):
    z={};r=raw.get(t)
    if not r:return z
    p=r[1];z["entry_price"]=p
    for n in (4,12,24):
        rr=[raw.get(k) for k in range(t,t+n*H,H)]
        if t+n*H>cut or any(x is None for x in rr):continue
        z["net"+str(n)]=net(rr[-1][4],p);z["peak"+str(n)]=net(max(x[2] for x in rr),p);z["low"+str(n)]=min(0.,net(min(x[3] for x in rr),p))
    # Separate stop/target proxy: +1% net vs -1% net, 4h max; same-bar ambiguity explicit.
    rr=[raw.get(k) for k in range(t,t+4*H,H)]
    if t+4*H<=cut and all(x is not None for x in rr):
        result="TIME";v=net(rr[-1][4],p)
        for x in rr:
            if net(x[1],p)<=-1:result="STOP_GAP";v=net(x[1],p);break
            if net(x[1],p)>=1:result="TARGET_GAP";v=net(x[1],p);break
            hit=net(x[2],p)>=1;stop=net(x[3],p)<=-1
            if hit and stop:result="AMBIGUOUS";v=None;break
            if stop:result="STOP";v=-1.;break
            if hit:result="TARGET";v=1.;break
        z.update(first4=result,first4_net=v)
    return z
def aggregate(rr):
    return (rr[0][0],rr[0][1],max(r[2] for r in rr),min(r[3] for r in rr),rr[-1][4],sum(r[5] for r in rr),sum(r[6] for r in rr))
def verified_window(by,raw,t,step):
    # Full 4h lower-resolution series and exact hourly OHLCV consistency (tolerances only for rounding).
    rr=[by.get(k) for k in range(t,t+4*H,step)]
    if any(r is None for r in rr):return None,"missing"
    n=H//step
    for i in range(4):
        hourly=raw.get(t+i*H)
        if hourly is None:return None,"hour_missing"
        a=aggregate(rr[i*n:(i+1)*n])
        if not all(math.isclose(x,y,rel_tol=1e-7,abs_tol=.01 if j==6 else 1e-9) for j,(x,y) in enumerate(zip(a,hourly))):return None,"mismatch"
    return rr,"ok"
def fine_hit(rr,p,step):
    v=net(rr[-1][4],p);status="TIME";minute=240
    for i,x in enumerate(rr):
        minute=i*step//60
        op=net(x[1],p)
        if op<=-1:status="STOP_GAP";v=op;break
        if op>=1:status="TARGET_GAP";v=op;break
        hit=net(x[2],p)>=1;stop=net(x[3],p)<=-1
        minute=(i+1)*step//60 # interval end, not an exact execution time
        if hit and stop:status="AMBIGUOUS";v=None;break
        if stop:status="STOP";v=-1.;break
        if hit:status="TARGET";v=1.;break
        minute=240
    return status,v,minute
def fine_audit(m,raw,t,cut,ctx):
    out={}
    if t+4*H>cut or not seq(raw,t+4*H,4):
        return dict(fine5_status="hour_missing_or_censored",fine15_status="hour_missing_or_censored")
    p=raw[t][1]
    five=None
    try:
        by=validmap(ctx["candles"](m,5,t+4*H,48),ctx)
        five,status=verified_window(by,raw,t,300)
        out["fine5_status"]=status
    except Exception as e:out.update(fine5_status="error",fine5_error=str(e))
    fifteen=None
    if five:
        fifteen=[aggregate(five[i:i+3]) for i in range(0,48,3)]
        out.update(fine15_status="ok",fine15_source="5m_aggregate")
    else:
        try:
            by=validmap(ctx["candles"](m,15,t+4*H,16),ctx)
            fifteen,status=verified_window(by,raw,t,900)
            out.update(fine15_status=status,fine15_source="native")
        except Exception as e:out.update(fine15_status="error",fine15_error=str(e))
    for name,rr,step in (("5",five,300),("15",fifteen,900)):
        if rr is None:continue
        why,v,minute=fine_hit(rr,p,step)
        out.update({"fine"+name+"_hit":why,"fine"+name+"_net":v,"fine"+name+"_end_min":minute,
            "fine"+name+"_conservative":-1. if why=="AMBIGUOUS" else v,
            "fine"+name+"_low_first_pct":net(rr[0][3],p)})
    if five:
        out["low5min_pct"]=net(five[0][3],p)
        out["low15min_pct"]=net(min(r[3] for r in five[:3]),p)
    elif fifteen:out["low15min_pct"]=net(fifteen[0][3],p)
    return out
def evaluate(m,start,cut,anchor,ctx,precision):
    cut4=(cut-anchor)//S*S+anchor
    by,cov=collect(m,240,cut4,start-16*D-S,ctx,repair_limit=0)
    c=dict(record_type="coverage",market=m,**cov,setup_hours=0,setup_boundaries=0,hour_bars=0,confirm_unknown=0,raw_buy=0,episodes=0,fine_requested=0)
    if not by:return [],c
    oldest=min(by);possible=[];cache={}
    for t in range(start,cut,H):
        if oldest+S>t-14*D:continue
        b=(t-H-anchor)//S*S+anchor
        if b not in cache:cache[b]=setup_cached(by,b,ctx)
        s=cache[b]
        if s is not None:possible.append((t,s))
    c["setup_hours"]=len(possible);c["setup_boundaries"]=len(cache)
    if not possible:return [],c
    early=possible[0][0]-4*H
    raw=validmap(ctx["candles"](m,60,cut,200,pages=math.ceil((cut-early)/H/200)),ctx)
    c["hour_bars"]=len(raw);rows=[];next_allowed={k:0 for k in LABELS}
    for t,(s,w) in possible:
        ok=first_confirm(raw,t)
        if ok is None:c["confirm_unknown"]+=1;continue
        if not ok:continue
        c["raw_buy"]+=1
        body=pct(raw[t-H][4],raw[t-H][1])
        passed={"BASE":True,"B2":None if w is None else w>=.6 and body<=2,"C2":None if w is None else w>=.7 and body<=2,"C1":None if w is None else w>=.7 and body<=1}
        selected=[]
        for k,v in passed.items():
            if v is True and t>=next_allowed[k]:
                next_allowed[k]=t+D;selected.append(k)
        if not selected:continue
        z=dict(record_type="detail",market=m,ts=t,time=ctx["iso"](t),wick4_max_ratio=w,body_pct=body,down_bars=s["down_bars"],**outcome(raw,t,cut))
        z.update({"pass_"+k:v for k,v in passed.items()})
        z.update({"selected_"+k:k in selected for k in LABELS})
        if precision=="fine" and any(k!="BASE" for k in selected):
            c["fine_requested"]+=1;z.update(fine_audit(m,raw,t,cut,ctx))
        rows.append(z)
    c["episodes"]=sum(r["selected_BASE"] for r in rows)
    c["fine5_ok"]=sum(r.get("fine5_status")=="ok" for r in rows)
    c["fine15_ok"]=sum(r.get("fine15_status")=="ok" for r in rows)
    return rows,c
def summarize(rows,start,cut):
    out=[]
    split=start+(cut-start)*2//3
    for scope in ("ALL","EARLY","LATE"):
        base=[r for r in rows if scope=="ALL" or (r["ts"]<split)==(scope=="EARLY")]
        for key,label in LABELS.items():
            rs=[r for r in base if r["selected_"+key]]
            z=dict(record_type="summary",scope=scope,rule=key,label=label,signals=len(rs),base_signals=sum(r["selected_BASE"] for r in base),
                markets=len({r["market"] for r in rs}),signal_days=len({r["time"][:10] for r in rs}))
            daily={}
            for r in rs:daily[r["time"][:10]]=daily.get(r["time"][:10],0)+1
            z["max_daily"]=max(daily.values(),default=0)
            for n in (4,12,24):
                ok=[r for r in rs if "net"+str(n) in r];v=[r["net"+str(n)] for r in ok]
                z.update({"valid"+str(n):len(ok),"mean"+str(n):statistics.fmean(v) if v else None,"median"+str(n):med(v),
                    "win"+str(n):100*sum(x>0 for x in v)/len(v) if v else None,
                    "hit1_"+str(n):sum(r["peak"+str(n)]>=1 for r in ok),"low1_"+str(n):sum(r["low"+str(n)]<=-1 for r in ok),
                    "low3_"+str(n):sum(r["low"+str(n)]<=-3 for r in ok)})
            v=[r["first4_net"] for r in rs if r.get("first4_net") is not None]
            con=[-1. if r.get("first4")=="AMBIGUOUS" else r["first4_net"] for r in rs if r.get("first4")=="AMBIGUOUS" or r.get("first4_net") is not None]
            z.update(first_valid=len(v),first_mean=statistics.fmean(v) if v else None,first_conservative=statistics.fmean(con) if con else None,ambiguous4=sum(r.get("first4")=="AMBIGUOUS" for r in rs))
            for k in ("5","15"):
                # BASE intentionally not fine-audited as a full cohort.
                checked=[r for r in rs if r.get("fine"+k+"_status")=="ok"] if key!="BASE" else []
                vv=[r["fine"+k+"_conservative"] for r in checked]
                z.update({"fine"+k+"_checked":len(checked),"fine"+k+"_conservative_mean":statistics.fmean(vv) if vv else None,
                    "fine"+k+"_target":sum(r.get("fine"+k+"_hit") in ("TARGET","TARGET_GAP") for r in checked),
                    "fine"+k+"_stop":sum(r.get("fine"+k+"_hit") in ("STOP","STOP_GAP") for r in checked),
                    "fine"+k+"_ambiguous":sum(r.get("fine"+k+"_hit")=="AMBIGUOUS" for r in checked)})
            out.append(z)
    return out
def run(ctx,days,mode,precision):
    begin=time.monotonic()
    try:
        end=int(ctx["now"]().timestamp());p4=ctx["candles"]("KRW-BTC",240,end,8,latest=True);ph=ctx["candles"]("KRW-BTC",60,end,8,latest=True)
        if len(p4)<2 or len(ph)<2:raise ValueError("BTC 봉 경계 부족")
        anchor=p4[-1][0]%S;ha=ph[-1][0]%H
        if anchor%H!=ha:raise ValueError("시간봉 경계 불일치")
        cut=(end-ha)//H*H+ha;start=cut-days*D
        if not any(r[0]==cut-H and ctx["r131valid"](r) for r in ph):raise ValueError("BTC 완료봉 부족")
        markets=sorted({r["market"] for r in ctx["api"]("market/all") if r["market"].startswith("KRW-") and r["market"][4:] not in ctx["STABLE"] and r["market"]!="KRW-BTC"})
        total=len(markets)
        if mode=="sample" and total>80:markets=[markets[i*total//80] for i in range(80)]
        if not markets:raise ValueError("시장 목록 없음")
        patch(phase="4h 캐시 → 1h 독립 신호" + (" → 정밀검증" if precision=="fine" else ""),total=len(markets),universe=len(markets),days=days,mode=mode)
        rows=[];coverage=[];errors=[]
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs={pool.submit(evaluate,m,start,cut,anchor,ctx,precision):m for m in markets}
            for f in as_completed(jobs):
                m=jobs[f]
                try:rr,c=f.result();rows.extend(rr);coverage.append(c)
                except Exception as e:errors.append(dict(record_type="error",market=m,error=repr(e)))
                with LOCK:STATE["done"]+=1;STATE["error_count"]=len(errors)
        rows.sort(key=lambda r:(r["ts"],r["market"]));summary=summarize(rows,start,cut)
        meta=dict(record_type="settings",version=VERSION,days=days,mode=mode,precision=precision,universe=len(markets),total_universe=total,start=ctx["iso"](start),end=ctx["iso"](cut),
            raw_signals=sum(r.get("raw_buy",0) for r in coverage),selected_signals=sum(r["selected_BASE"] for r in rows),fee_roundtrip_pct=.08,
            notes="Independent 24h cooldown by rule; BASE T415, B2 wick60 chase2, C2 wick70 chase2, C1 wick70 chase1. 4h setup cached by boundary. Next 1h open and fixed 4/12/24h closes. +1/-1 net first-hit proxy, same-bar ambiguous separately and conservative stop. FAST no fine candles; FINE only union of B2/C2/C1 selections, not BASE cohort. No synthetic bars, no slippage; current listings, 14d observed history. Not portfolio simulation.")
        allrows=[meta]+summary+rows+coverage+errors
        fields=list(dict.fromkeys(k for r in allrows for k in r));b=io.StringIO();w=csv.DictWriter(b,fieldnames=fields);w.writeheader();w.writerows(allrows)
        name="BITHUMB_SCALP_REVERSE_V0_4_LIGHT_"+str(days)+"D_"+mode.upper()+"_"+precision.upper()+"_"+ctx["now"]().astimezone(ctx["KST"]).strftime("%Y%m%d%H%M")+".csv"
        patch(status="done",phase="완료",summary=summary,meta=meta,errors=errors,error_count=len(errors),csv_bytes=("\ufeff"+b.getvalue()).encode(),csv_name=name,elapsed=round(time.monotonic()-begin,1))
    except Exception as e:patch(status="error",phase="실패",errors=[dict(error=repr(e))],error_count=1)
def start(ctx,days,mode,precision):
    with LOCK:
        if STATE["status"]=="running":return False
        STATE.clear();STATE.update(status="running",phase="준비",done=0,total=0,summary=[],errors=[],error_count=0,scan_id=str(time.time_ns()))
    threading.Thread(target=run,args=(ctx,days,mode,precision),daemon=True).start();return True
HTML=r"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BITHUMB SCALP REVERSE V0.4 LIGHT</title><style>
*{box-sizing:border-box}[hidden]{display:none!important}body{max-width:900px;margin:auto;padding:14px;background:#f5f8f7;color:#172a23;font:14px/1.6 system-ui}section{background:white;border:1px solid #d7e3dd;border-radius:12px;margin:12px 0;padding:14px}h1{font-size:23px}h2{font-size:17px}small{display:block;color:#53645d}button,a,select{font:inherit;border:1px solid #a8bfb3;border-radius:8px;padding:10px;background:white;color:#176345;text-decoration:none;display:inline-block;margin:4px 0}button{background:#176345;color:white;width:100%}button:disabled{opacity:.5}progress{width:100%}pre{white-space:pre-wrap;color:#b33b39}.scroll{overflow:auto}table{border-collapse:collapse;white-space:nowrap;width:100%;font-size:12px}td,th{padding:7px;border-bottom:1px solid #ddd;text-align:right}td:first-child,th:first-child{text-align:left}</style>
<h1>BITHUMB SCALP REVERSE V0.4 LIGHT</h1><small>단타 3가지 조건 독립 검증 · 기본 고속 모드 · 자동 주문 없음</small><a href="/live29">← 통합 LIVE</a>
<section><label>기간 <select id="days"><option value="30">30일</option><option value="90">90일</option></select></label> <label>대상 <select id="mode"><option value="sample">80종목</option><option value="all">전체 KRW 알트</option></select></label><label>검증 <select id="precision"><option value="fast">고속 (1h)</option><option value="fine">정밀 (개선형 5m/15m)</option></select></label><button id="go">단타 BUY 역추적 시작</button><p id="phase">대기</p><progress id="bar" max="1" value="0"></progress><p id="info"></p><pre id="errors"></pre><small>기존 BUY와 B2(60%/2%), C2(70%/2%), C1(70%/1%)을 각 검색식별 24시간 중복 제한으로 독립 비교. 고속은 1시간봉으로 4/12/24시간 가격 및 +1/-1 순수익 첫 도달 추정, 동봉 모호 손절 가정 별도. 정밀은 개선형 3개 선택 사례 합집합만 5m/15m 조회, BASE 정밀 비교 없음. 동일 종목·시각은 한 번만 조회. 기존 4h 꼬리 형상 정의 유지. 실제 주문 없음, 왕복 0.08%, 슬리피지 없음. 현재 상장 종목·14일 이전 관측 봉 필요.</small></section>
<section><h2>지표별 결과</h2><label>기간 구분 <select id="scope"><option>ALL</option><option>EARLY</option><option>LATE</option></select></label> <label>평가 <select id="h"><option>4</option><option>12</option><option>24</option></select>시간</label><div class="scroll"><table id="summary"></table></div><small>검색식마다 24시간 중복 제한을 따로 적용. EARLY는 앞 2/3, LATE는 뒤 1/3. 같은 기간 내 탐색이며 외부 검증 아님. 첫 도달은 최대 4h, 동봉 모호는 손절 가정. 정밀 데이터는 개선형에만 제공.</small><a id="csv" hidden>전체 CSV 받기</a></section>
<script>
const $=x=>document.getElementById(x);let data=[],loaded=null,busy=false,starting=false;
const f=v=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(2):'—';
function table(id,heads,rows){let h=$(id);h.replaceChildren();for(let [i,r] of [heads,...rows].entries()){let tr=document.createElement('tr');for(let v of r){let c=document.createElement(i?'td':'th');c.textContent=v??'—';tr.append(c)}h.append(tr)}}
function draw(){let k=$('h').value;table('summary',['조건','신호','최다 일일','유효','평균 순%','중앙 순%','수익 비율%','+1% 도달','-1% 하락','1h 보수 첫도달%','동봉 모호','5m 검증','5m 보수 평균%','15m 검증','15m 보수 평균%'],data.filter(r=>r.scope===$('scope').value).map(r=>[r.label,r.signals,r.max_daily,r['valid'+k],f(r['mean'+k]),f(r['median'+k]),f(r['win'+k]),r['hit1_'+k],r['low1_'+k],f(r.first_conservative),r.ambiguous4,r.fine5_checked,f(r.fine5_conservative_mean),r.fine15_checked,f(r.fine15_conservative_mean)]))}
$('scope').onchange=$('h').onchange=draw;
function opts(){$('mode').options[1].disabled=$('days').value==='90';if($('mode').options[1].disabled)$('mode').value='sample'}
$('days').onchange=opts;opts();
async function poll(){if(busy||starting)return;busy=true;try{let r=await fetch('/scalpreverse04/status',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);let s=await r.json();$('go').disabled=$('days').disabled=$('mode').disabled=$('precision').disabled=s.status==='running';$('phase').textContent=s.phase+' '+s.done+'/'+s.total;$('bar').max=Math.max(1,s.total);$('bar').value=s.done;$('info').textContent=s.universe?'대상 '+s.universe+' · 오류 '+(s.error_count||0)+' · '+(s.elapsed??'—')+'초':'';$('errors').textContent=(s.error_preview||[]).map(e=>(e.market||'')+' '+e.error).join('\n');if(s.status==='done'&&loaded!==s.scan_id){let rr=await fetch('/scalpreverse04/results',{cache:'no-store'});if(!rr.ok)throw Error('결과 HTTP '+rr.status);let d=await rr.json();if(d.scan_id!==s.scan_id)return;loaded=s.scan_id;data=d.summary;draw();$('csv').href='/scalpreverse04/csv?scan_id='+encodeURIComponent(loaded);$('csv').hidden=false;$('info').textContent+=' · 원시 BUY '+d.meta.raw_signals+' · 중복 제거 '+d.meta.selected_signals}}catch(e){$('phase').textContent='연결 오류: '+e.message}finally{busy=false}}
$('go').onclick=async()=>{if(starting||busy)return;starting=true;$('go').disabled=true;try{let r=await fetch('/scalpreverse04/start?mode='+$('mode').value+'&days='+$('days').value+'&precision='+$('precision').value,{method:'POST'});if(!r.ok||!(await r.json()).started)throw Error('검색 실행 중');loaded=null;$('csv').hidden=true;$('summary').replaceChildren()}catch(e){$('phase').textContent=e.message}finally{starting=false;poll()}};poll();setInterval(poll,2000);
</script></html>"""
def handle(h,u,ctx,post=False):
    p=u.path
    if not(p=="/scalpreverse04" or p.startswith("/scalpreverse04/")):return False
    q=parse_qs(u.query)
    if post and p=="/scalpreverse04/start":
        mode=q.get("mode",["sample"])[0];days=q.get("days",["30"])[0];precision=q.get("precision",["fast"])[0]
        if precision not in ("fast","fine") or mode not in ("all","sample") or days not in ("30","90") or (days=="90" and mode=="all"):h.js({"error":"invalid options"},400)
        else:h.js({"started":start(ctx,int(days),mode,precision)})
    elif not post and p=="/scalpreverse04":h.send(HTML,"text/html; charset=utf-8")
    elif not post and p=="/scalpreverse04/status":
        with LOCK:
            d={k:v for k,v in STATE.items() if k not in ("summary","details","errors","csv_bytes","meta")};d["error_preview"]=STATE["errors"][:8]
        h.js(d)
    elif not post and p=="/scalpreverse04/results":
        with LOCK:d=dict(scan_id=STATE.get("scan_id"),summary=STATE["summary"],meta=STATE.get("meta",{}))
        h.js(d)
    elif not post and p=="/scalpreverse04/csv":
        with LOCK:
            ok=STATE["status"]=="done" and q.get("scan_id",[""])[0]==STATE.get("scan_id");b=STATE.get("csv_bytes");name=STATE.get("csv_name")
        if not ok or not b:h.js({"error":"scan again"},409)
        else:h.send(b,"text/csv; charset=utf-8",filename=name)
    else:h.js({"error":"not found"},404)
    return True
