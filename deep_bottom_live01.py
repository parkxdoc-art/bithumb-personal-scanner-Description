"""DEEP BOTTOM LIVE V0.1: closed 4h candles, research signals only."""
import csv,io,math,time,threading
from concurrent.futures import ThreadPoolExecutor,as_completed
from urllib.parse import parse_qs
from deep_bottom01 import score_flags,pct,seq
from market_cycle03 import collect
VERSION="BITHUMB DEEP BOTTOM LIVE V0.1"
STEP=14400
D=86400
LOCK=threading.Lock()
STATE=dict(status="idle",phase="대기",done=0,total=0,rows=[],errors=[],coverage=[])
LABELS={"rsi_oversold":"최근 3일 RSI 30 이하","rsi_rising":"RSI 상승","volume_surge":"최근 3일 거래량 2배 이상","higher_lows":"3봉 연속 저점 상승","bb_reentry":"볼밴 하단 이탈 후 복귀","macd_improve":"MACD 히스토그램 3회 연속 개선","obv_turn":"OBV 상승 전환"}
def patch(**kw):
    with LOCK:STATE.update(kw)
def evaluate(by,cut,minimum):
    rr=seq(by,cut,360,STEP)
    if not rr:return None,"history60_missing"
    p=rr[-1][4];hi=max(r[2] for r in rr);lo=min(r[3] for r in rr[-84:])
    dd=pct(p,hi);dist=pct(p,lo);q=sum(r[6] for r in rr[-6:])
    z=dict(reference_close=p,high60=hi,low14=lo,drawdown60_pct=dd,distance14low_pct=dist,turnover24=q)
    if q<minimum:return z,"turnover_low"
    if dd>-40:return z,"drawdown_not_met"
    if dist>5:return z,"not_near_low"
    z.update(score_flags(rr[-58:],18))
    score=z["score"]
    if score<3:return z,"score_below3"
    z["grade"]="BUY 후보" if score>=5 else "STRONG WATCH" if score==4 else "WATCH"
    return z,"candidate"
def run(ctx,minimum):
    begin=time.monotonic();errors=[];coverage=[];hits=[]
    try:
        api=ctx["api"];now=ctx["now"];iso=ctx["iso"]
        end=int(now().timestamp());probe=ctx["candles"]("KRW-BTC",240,end+1,8,latest=True)
        if len(probe)<2:raise RuntimeError("BTC 4시간봉 경계 확인 실패")
        anchor=probe[-1][0]%STEP;cut=(end-anchor)//STEP*STEP+anchor
        if any(r[0]%STEP!=anchor for r in probe) or not any(r[0]==cut-STEP and ctx["r131valid"](r) for r in probe):raise RuntimeError("완료 4시간봉 지연")
        markets=sorted({x["market"] for x in api("market/all") if x["market"].startswith("KRW-") and x["market"]!="KRW-BTC" and x["market"][4:] not in ctx["STABLE"]})
        if not markets:raise RuntimeError("원화마켓 목록 없음")
        patch(phase="60일 4시간봉 수집 및 반등 점수 계산",total=len(markets),signal_time=iso(cut),anchor=anchor,minimum=minimum)
        def fetch(m):
            by,cv=collect(m,240,cut,cut-60*D,ctx,repair_limit=2)
            z,status=evaluate(by,cut,minimum)
            return dict(cv,market=m,record_type="coverage",status=status,**(z or {})),z,status
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs={pool.submit(fetch,m):m for m in markets}
            for f in as_completed(jobs):
                m=jobs[f]
                try:
                    cv,z,status=f.result();coverage.append(cv)
                    if status=="candidate":hits.append(dict(z,market=m,signal_time=iso(cut),signal_ts=cut,version=VERSION))
                except Exception as e:
                    errors.append(dict(record_type="error",market=m,error=str(e)))
                    coverage.append(dict(record_type="coverage",market=m,status="error"))
                with LOCK:STATE["done"]+=1;STATE["error_count"]=len(errors)
        patch(phase="후보 현재가 확인",done=0,total=len(hits),universe=len(markets),valid_markets=sum(r["status"] not in ("history60_missing","error") for r in coverage))
        results=[]
        for i in range(0,len(hits),40):
            group=hits[i:i+40];quotes={};err=""
            try:quotes={r["market"]:r for r in api("ticker",markets=",".join(r["market"] for r in group))}
            except Exception as e:err=str(e)
            at=int(now().timestamp())
            for r in group:
                q=quotes.get(r["market"])
                a=dict(r,record_type="candidate",observed_at=iso(at),observed_ts=at,current_price=None,quote_status="미확인")
                try:
                    if not q:raise ValueError(err or "현재가 누락")
                    p=float(q["trade_price"]);ts=int(q.get("trade_timestamp") or q["timestamp"])//1000
                    if not math.isfinite(p) or p<=0 or not 0<=at-ts<=120:raise ValueError("현재가 지연")
                    a.update(current_price=p,quote_ts=ts,quote_age_seconds=at-ts,quote_status="확인",drift_pct=pct(p,r["reference_close"]),current_drawdown_pct=pct(p,r["high60"]),current_distance14low_pct=pct(p,r["low14"]))
                    a["current_gate_ok"]=a["current_drawdown_pct"]<=-40 and a["current_distance14low_pct"]<=5
                except Exception as e:
                    a["quote_error"]=str(e);errors.append(dict(record_type="error",market=r["market"],error="현재가: "+str(e)))
                results.append(a)
                with LOCK:STATE["done"]+=1;STATE["error_count"]=len(errors)
        if (int(now().timestamp())-anchor)//STEP*STEP+anchor!=cut:raise RuntimeError("검색 중 4시간봉 경계 변경: 다시 검색")
        results.sort(key=lambda r:(-r["score"],r["drawdown60_pct"],r["market"]))
        meta=dict(record_type="settings",version=VERSION,signal_time=iso(cut),unit_minutes=240,universe=len(markets),valid_markets=sum(r["status"] not in ("history60_missing","error") for r in coverage),minimum=minimum,elapsed_seconds=round(time.monotonic()-begin,1),notes="60 complete calendar days actual 4h bars; completed-close signal, live quote separate, no automatic trades; score not independently validated. No cooldown for snapshots.")
        allrows=[meta]+results+coverage+errors
        fields=list(dict.fromkeys(k for r in allrows for k in r));buf=io.StringIO();w=csv.DictWriter(buf,fieldnames=fields);w.writeheader();w.writerows(allrows)
        filename="BITHUMB_DEEP_BOTTOM_LIVE_V0_1_"+now().astimezone(ctx["KST"]).strftime("%Y%m%d%H%M")+".csv"
        patch(status="done",phase="완료",rows=results,coverage=coverage,errors=errors,error_count=len(errors),elapsed_seconds=meta["elapsed_seconds"],csv_bytes=("\ufeff"+buf.getvalue()).encode(),csv_name=filename)
    except Exception as e:patch(status="error",phase="실패",errors=errors+[dict(error=str(e))],error_count=len(errors)+1)
def start(ctx,minimum):
    with LOCK:
        if STATE["status"]=="running":return False
        STATE.clear();STATE.update(status="running",phase="준비",scan_id=str(time.time_ns()),done=0,total=0,rows=[],errors=[],coverage=[],error_count=0)
    threading.Thread(target=run,args=(ctx,minimum),daemon=True).start();return True
HTML=r"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BITHUMB DEEP BOTTOM LIVE V0.1</title><style>
*{box-sizing:border-box}[hidden]{display:none!important}body{max-width:820px;margin:auto;padding:16px;background:#f6f8f7;color:#192421;font:15px/1.55 system-ui}section,article{background:white;border:1px solid #e0e7e3;border-radius:14px;padding:14px;margin:10px 0}h1{font-size:24px;margin:8px 0}h2,h3{font-size:18px;margin:0 0 8px}button,a,select{font:inherit;border:1px solid #dce4df;border-radius:10px;padding:11px;background:white;color:#16734e;text-decoration:none;display:inline-block;margin:4px 0}#go{display:block;width:100%;background:#16734e;color:white;font-weight:bold}button:disabled{opacity:.5}small{display:block;color:#64716b}progress{width:100%;accent-color:#16734e}pre{white-space:pre-wrap;overflow-wrap:anywhere;color:#b33b39}.line{display:flex;justify-content:space-between;gap:8px;margin:6px 0}.line b{text-align:right}.bars{display:flex;gap:4px;margin:9px 0}.bars i{flex:1;height:9px;border-radius:4px;background:#dce4df}.bars .yes{background:#16734e}.buy{color:#16734e}.watch{color:#9a6400}.warn{color:#b33b39}summary{cursor:pointer}nav{display:flex;gap:8px;flex-wrap:wrap}</style>
<h1>최저점 스캐너</h1><small>BITHUMB DEEP BOTTOM LIVE V0.1 · 완료 4시간봉 · 연구용</small><nav><a href="/live32">← 통합 스캐너</a><a href="/deepbottom01">과거 검증</a></nav>
<section><label>24시간 거래대금 <select id="minimum"><option value="0">제한 없음</option><option value="50000000">5천만원</option><option value="100000000">1억원</option></select></label><button id="go">전체 KRW 최저점 검색</button><p id="phase">대기</p><progress id="bar" max="1" value="0"></progress><p id="audit"></p><pre id="errors"></pre><small>60일 실제 연속 4시간봉 360개 필수. 완료봉 종가가 60일 최고가 대비 -40% 이하, 14일 최저가 대비 +5% 이내. 3점 WATCH / 4점 STRONG WATCH / 5~7점 BUY 후보. 최근 하락장 검증 손실이 컸으며 실제 최저점·반등을 보장하지 않음. 검색 시점 가격은 실제 체결가 아님. 자동 주문 없음.</small></section>
<section><h2>검색 결과</h2><label>등급 <select id="grade"><option value="all">전체 후보</option><option>BUY 후보</option><option>STRONG WATCH</option><option>WATCH</option></select></label> <a id="csv" hidden>통합 CSV 받기</a><p id="count"></p><div id="results">검색 전</div></section>
<script>
const $=x=>document.getElementById(x),keys=['rsi_oversold','rsi_rising','volume_surge','higher_lows','bb_reentry','macd_improve','obv_turn'],labels=['최근 3일 RSI 30 이하','RSI 상승','최근 3일 거래량 2배 이상','3봉 연속 저점 상승','볼밴 하단 이탈 후 복귀','MACD 히스토그램 3회 연속 개선','OBV 상승 전환'];let rows=[],loaded=null,busy=false,starting=false;
const fmt=(v,n=2)=>typeof v==='number'&&Number.isFinite(v)?v.toLocaleString('ko-KR',{maximumFractionDigits:n}):'미확인';
function node(tag,t,cls){let e=document.createElement(tag);if(t!=null)e.textContent=t;if(cls)e.className=cls;return e}
function line(c,k,v){let d=node('div',null,'line');d.append(node('span',k),node('b',v));c.append(d)}
function draw(){let selected=rows.filter(r=>$('grade').value==='all'||r.grade===$('grade').value),out=$('results');out.replaceChildren();$('count').textContent='전체 '+rows.length+' · BUY 후보 '+rows.filter(r=>r.grade==='BUY 후보').length+' · STRONG '+rows.filter(r=>r.grade==='STRONG WATCH').length+' · WATCH '+rows.filter(r=>r.grade==='WATCH').length;if(!selected.length){out.textContent='해당 후보 없음';return}for(let r of selected){let c=node('article');c.append(node('h3',r.market+' · '+r.grade,r.score>=5?'buy':'watch'),node('p','반등 징후 '+r.score+'/7'));let bar=node('div',null,'bars');for(let k of keys)bar.append(node('i',null,r[k]?'yes':''));c.append(bar);line(c,'60일 고점 대비',fmt(r.drawdown60_pct)+'%');line(c,'14일 저점 대비',fmt(r.distance14low_pct)+'%');line(c,'완료봉 종가',fmt(r.reference_close,8)+'원');line(c,'조회 현재가',r.current_price==null?'미확인':fmt(r.current_price,8)+'원');line(c,'신호 시각',r.signal_time);line(c,'현재가 조회 시각',r.observed_at);if(r.current_price==null)c.append(node('small','현재가 미확인 · 진입 판단 보류','warn'));else if(!r.current_gate_ok)c.append(node('small','조회 현재가가 필수 가격 범위를 벗어남 · 추격 주의','warn'));let d=node('details');d.append(node('summary','검색 이유 및 지표 확인'));keys.forEach((k,i)=>line(d,labels[i],r[k]?'충족':'미충족'));line(d,'RSI',fmt(r.rsi));line(d,'60일 최고가',fmt(r.high60,8));line(d,'14일 최저가',fmt(r.low14,8));line(d,'24h 거래대금',fmt(r.turnover24,0)+'원');line(d,'완료봉 대비 현재가',fmt(r.drift_pct)+'%');c.append(d);out.append(c)}}
$('grade').onchange=draw;
async function poll(){if(busy||starting)return;busy=true;try{let r=await fetch('/deepbottomlive01/status',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);let s=await r.json();$('go').disabled=$('minimum').disabled=s.status==='running';$('phase').textContent=s.phase+' '+s.done+'/'+s.total;$('bar').max=Math.max(1,s.total);$('bar').value=s.done;$('audit').textContent='유효 종목 '+(s.valid_markets??'—')+'/'+(s.universe??'—')+' · 오류 '+(s.error_count||0)+' · '+(s.elapsed_seconds??'—')+'초';$('errors').textContent=(s.error_preview||[]).map(e=>(e.market||'')+' '+e.error).join('\n');if(s.status==='done'&&loaded!==s.scan_id){let rr=await fetch('/deepbottomlive01/results',{cache:'no-store'});if(!rr.ok)throw Error('결과 HTTP '+rr.status);let d=await rr.json();if(d.scan_id!==s.scan_id)return;loaded=s.scan_id;rows=d.rows;draw();$('csv').href='/deepbottomlive01/csv?scan_id='+encodeURIComponent(loaded);$('csv').hidden=false}}catch(e){$('phase').textContent='연결 오류: '+e.message}finally{busy=false}}
$('go').onclick=async()=>{if(starting||busy)return;starting=true;$('go').disabled=true;try{let r=await fetch('/deepbottomlive01/start?minimum='+$('minimum').value,{method:'POST'});if(!r.ok||!(await r.json()).started)throw Error('검색 실행 중');loaded=null;rows=[];$('csv').hidden=true;$('results').textContent='검색 중';$('count').textContent=''}catch(e){$('phase').textContent=e.message}finally{starting=false;poll()}};poll();setInterval(poll,2000);
</script></html>"""
def handle(h,u,ctx,post=False):
    p=u.path
    if not(p=="/deepbottomlive01" or p.startswith("/deepbottomlive01/")):return False
    q=parse_qs(u.query)
    if post and p=="/deepbottomlive01/start":
        v=q.get("minimum",["0"])[0]
        if v not in ("0","50000000","100000000"):h.js({"error":"invalid options"},400)
        else:h.js({"started":start(ctx,int(v))})
    elif not post and p=="/deepbottomlive01":h.send(HTML,"text/html; charset=utf-8")
    elif not post and p=="/deepbottomlive01/status":
        with LOCK:
            d={k:v for k,v in STATE.items() if k not in ("rows","coverage","errors","csv_bytes")};d["error_preview"]=STATE["errors"][:8]
        h.js(d)
    elif not post and p=="/deepbottomlive01/results":
        with LOCK:d=dict(scan_id=STATE.get("scan_id"),rows=STATE["rows"])
        h.js(d)
    elif not post and p=="/deepbottomlive01/csv":
        with LOCK:
            ok=STATE["status"]=="done" and q.get("scan_id",[""])[0]==STATE.get("scan_id");b=STATE.get("csv_bytes");name=STATE.get("csv_name")
        if not ok or not b:h.js({"error":"scan again"},409)
        else:h.send(b,"text/csv; charset=utf-8",filename=name)
    else:h.js({"error":"not found"},404)
    return True
