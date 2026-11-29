"""SCALP REVERSE V0.3: paired causal T415 candidate audit; no orders."""
import csv,io,math,statistics,threading,time
from concurrent.futures import ThreadPoolExecutor,as_completed
from urllib.parse import parse_qs
from market_cycle03 import collect,validmap,net,med
VERSION="BITHUMB SCALP REVERSE V0.3"
H=3600;D=86400;S=14400
LOCK=threading.Lock()
STATE=dict(status="idle",phase="대기",done=0,total=0,summary=[],details=[],errors=[])
RULES={
 "DEPTH":("4h 20봉 실질 하락 5% 이상",lambda r:r["window_change_pct"]<=-5),
 "VOL":("1h 거래량 2배 이상",lambda r:r["confirm_volume_ratio"]>=2),
 "BODY":("돌파봉 종가 상위 25%·몸통 50% 이상",lambda r:r["close_loc"]>=.75 and r["body_ratio"]>=.5 if r["close_loc"] is not None else None),
 "CHASE":("돌파봉 상승 3% 이하",lambda r:r["body_pct"]<=3),
 "MA":("1h SMA5 위·SMA5 상승",lambda r:r["ma_recover"]),
 "RSI":("1h RSI14 상승·40~65",lambda r:r["rsi_recover"]),
 "MACD":("1h MACD 히스토그램 증가",lambda r:r["macd_rise"]),
 "RS":("직전 4h BTC 대비 초과 상승",lambda r:r["relative4"]>0 if r["relative4"] is not None else None),
 "LIQ":("최근 24h 거래대금 1억원 이상",lambda r:r["turnover24"]>=1e8 if r["turnover24"] is not None else None),
 "ATR":("돌파봉 몸통 0.5~2 ATR",lambda r:.5<=r["body_atr"]<=2 if r["body_atr"] is not None else None),
 "LOW":("직전 3개 시간봉 저점 상승",lambda r:r["higher_low"]),
 "BTC":("BTC 직전 4h 수익률 양수",lambda r:r["btc4"]>0 if r["btc4"] is not None else None),
 "DOJI1":("직전 1h 도지",lambda r:r["doji_prev1"]),
 "DOJI3":("돌파 전 1h 3봉 내 도지",lambda r:r["doji_prev3"]),
 "WICK1":("직전 1h 긴 아랫꼬리",lambda r:r["wick_prev1"]),
 "WICK3":("돌파 전 1h 3봉 내 긴 아랫꼬리",lambda r:r["wick_prev3"]),
 "DRAGON":("돌파 전 1h 잠자리형 도지",lambda r:r["dragon_prev3"]),
 "GRAVE":("돌파 전 1h 비석형 도지",lambda r:r["grave_prev3"]),
 "WICK4":("돌파 전 완료 4h 3봉 내 긴 아랫꼬리",lambda r:r["wick4_prev3"]),
 "DOJI4":("돌파 전 완료 4h 3봉 내 도지",lambda r:r["doji4_prev3"]),
 "WICK_CONFIRM":("돌파 양봉 자체 긴 아랫꼬리",lambda r:r["wick_confirm"]),
 "WICK_HOLD":("아랫꼬리 저점 유지 및 고가 돌파",lambda r:r["wick_hold"]),
 "WICK_LOW":("최근 6봉 저점 부근 긴 아랫꼬리",lambda r:r["wick_near_low"])
}
COMBOS={"PRICE":("DEPTH","BODY","CHASE"),"FLOW":("VOL","BODY","LIQ"),"TREND":("MA","RSI","MACD"),"MIX":("DEPTH","BODY","MA","RS"),"WICK_VOL":("WICK3","VOL"),"WICK_MA":("WICK_HOLD","MA"),"DOJI_MA":("DOJI3","MA"),"WICK_BODY":("WICK3","BODY")}
# Fixed hypotheses, not optimized thresholds.
RULES.update({
 "W60":("4h 아랫꼬리 60% 이상",lambda r:r["wick4_60"]),
 "W70":("4h 아랫꼬리 70% 이상",lambda r:r["wick4_70"]),
 "W4VOL":("4h 아랫꼬리 발생 거래량 1.5배",lambda r:r["wick4_volume"]),
 "W4LOW":("4h 아랫꼬리 최근 7일 저점 1% 이내",lambda r:r["wick4_low"]),
 "ENGULF":("직전 도지 후 상승 장악형",lambda r:r["doji_engulf"]),
 "W4JOINT":("동일 4h 아랫꼬리 저점 및 거래량 충족",lambda r:r["wick4_joint"]),
 "CH1":("돌파 양봉 1% 이하",lambda r:r["body_pct"]<=1),
 "CH2":("돌파 양봉 2% 이하",lambda r:r["body_pct"]<=2)
})
for wk in ("WICK4","W60","W70"):
    for ch in ("CH1","CH2","CHASE"):
        COMBOS[wk+"_"+ch]=(wk,ch)
COMBOS.update({"W4VOL_CH3":("W4VOL","CHASE"),"W4LOW_CH3":("W4LOW","CHASE"),
    "W4LOW_VOL":("W4JOINT","CHASE"),"DOJI_CH3":("DOJI3","CHASE")})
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
def any_shape(rows,key):
    if rows is None:return None
    return any(shape(r)[key] for r in rows)
def candle_features(raw,by,t,anchor):
    # Preceding 1h bars end BEFORE the confirming 1h candle begins.
    prev=seq(raw,t-H,3);one=shape(raw.get(t-2*H));confirm=shape(raw.get(t-H))
    boundary=(t-H-anchor)//S*S+anchor
    four=seq(by,boundary,3,S)
    hold=near=None
    if prev is not None:
        wickrows=[r for r in prev if shape(r)["wick"]]
        if not wickrows:hold=near=False
        else:
            # Most recent qualifying wick, no future bars.
            w=wickrows[-1];following=[raw.get(k) for k in range(w[0]+H,t,H)]
            if all(r is not None for r in following):
                hold=all(r[3]>=w[3] for r in following) and raw[t-H][4]>w[2]
            hist=seq(raw,w[0]+H,6)
            if hist is not None:
                near=w[3]<=min(r[3] for r in hist)*1.005
    return dict(doji_prev1=one["doji"] if one else None,wick_prev1=one["wick"] if one else None,
        doji_prev3=any_shape(prev,"doji"),wick_prev3=any_shape(prev,"wick"),
        dragon_prev3=any_shape(prev,"dragon"),grave_prev3=any_shape(prev,"grave"),
        doji4_prev3=any_shape(four,"doji"),wick4_prev3=any_shape(four,"wick"),
        wick_confirm=confirm["wick"] if confirm else None,wick_hold=hold,wick_near_low=near,
        prior_body_ratio=one["body"] if one else None,prior_lower_wick_ratio=one["lower"] if one else None,
        prior_upper_wick_ratio=one["upper"] if one else None,confirm_lower_wick_ratio=confirm["lower"] if confirm else None)
def detailed_shapes(raw,by,t,anchor):
    boundary=(t-H-anchor)//S*S+anchor;four=seq(by,boundary,3,S)
    z=dict(wick4_60=None,wick4_70=None,wick4_volume=None,wick4_low=None,
        wick4_max_ratio=None,wick4_max_volume_ratio=None,wick4_min_low_distance=None,doji_engulf=None)
    if four:
        good=[r for r in four if shape(r)["wick"]]
        z["wick4_max_ratio"]=max((shape(r)["lower"] for r in good),default=None)
        z["wick4_60"]=any(shape(r)["lower"]>=.60 for r in good)
        z["wick4_70"]=any(shape(r)["lower"]>=.70 for r in good)
        vols=[];lows=[];vu=lu=False
        for w in good:
            h=seq(by,w[0],6,S);hist=seq(by,w[0]+S,42,S)
            if h and statistics.fmean(r[5] for r in h)>0:
                vols.append(w[5]/statistics.fmean(r[5] for r in h))
            else:vu=True
            if hist:lows.append(pct(w[3],min(r[3] for r in hist)))
            else:lu=True
        z["wick4_max_volume_ratio"]=max(vols,default=None)
        z["wick4_min_low_distance"]=min(lows,default=None)
        z["wick4_volume"]=True if any(v>=1.5 for v in vols) else None if vu else False
        z["wick4_low"]=True if any(v<=1 for v in lows) else None if lu else False
        # Joint filter must refer to the same wick, not separate qualifying candles.
        joint=[];ju=False
        for w in good:
            h=seq(by,w[0],6,S);hist=seq(by,w[0]+S,42,S)
            if not h or not hist or statistics.fmean(r[5] for r in h)<=0:ju=True;continue
            joint.append(w[5]/statistics.fmean(r[5] for r in h)>=1.5 and pct(w[3],min(r[3] for r in hist))<=1)
        z["wick4_joint"]=True if any(joint) else None if ju else False
    else:z["wick4_joint"]=None
    p=raw.get(t-2*H);q=raw.get(t-H)
    if p and q:
        z["doji_engulf"]=shape(p)["doji"] and q[4]>q[1] and q[1]<=min(p[1],p[4]) and q[4]>max(p[1],p[4])
    return z
def feat(raw,btc,t,s,ctx,by,anchor):
    x=raw[t-H];o,hi,lo,cl=x[1:5];span=hi-lo
    rr=seq(raw,t,6);r24=seq(raw,t,24);r15=seq(raw,t,15);r35=seq(raw,t,36);b5=seq(btc,t,5);c5=seq(raw,t,5)
    ma=None
    if rr:
        c=[r[4] for r in rr];a=statistics.fmean(c[-5:]);b=statistics.fmean(c[:5]);ma=c[-1]>a and a>b
    rs0=rs1=mh0=mh1=None
    if r35:
        c=[r[4] for r in r35];rs0=ctx["rsi"](c[:-1]);rs1=ctx["rsi"](c)
        _,mh0=ctx["macd"](c[:-1]);_,mh1=ctx["macd"](c)
    atr=statistics.fmean(max(b[2]-b[3],abs(b[2]-a[4]),abs(b[3]-a[4])) for a,b in zip(r15,r15[1:])) if r15 else None
    bret=pct(b5[-1][4],b5[0][4]) if b5 else None
    rel=pct(c5[-1][4],c5[0][4])-bret if c5 and bret is not None else None
    z=dict(window_change_pct=s["window_change_pct"],pullback_pct=s["pullback_pct"],down_bars=s["down_bars"],confirm_volume_ratio=s["confirm_volume_ratio"],
        close_loc=(cl-lo)/span if span>0 else None,body_ratio=(cl-o)/span if span>0 else None,body_pct=pct(cl,o),
        ma_recover=ma,rsi14=rs1,rsi_prev=rs0,rsi_recover=40<=rs1<=65 and rs1>rs0 if rs0 is not None and rs1 is not None else None,
        macd_hist_pct=100*mh1/cl if mh1 is not None else None,macd_rise=mh1>mh0 if mh1 is not None and mh0 is not None else None,
        turnover24=sum(r[6] for r in r24) if r24 else None,body_atr=(cl-o)/atr if atr else None,
        higher_low=rr[-1][3]>rr[-2][3]>rr[-3][3] if rr else None,btc4=bret,relative4=rel)
    z.update(candle_features(raw,by,t,anchor))
    z.update(detailed_shapes(raw,by,t,anchor))
    for k,(_,f) in RULES.items():z["pass_"+k]=f(z)
    for k,ks in COMBOS.items():
        vs=[z["pass_"+j] for j in ks]
        z["pass_"+k]=False if False in vs else None if None in vs else True
    return z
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
def evaluate(m,start,cut,anchor,btc,ctx):
    cut4=(cut-anchor)//S*S+anchor
    by,cov=collect(m,240,cut4,start-16*D-S,ctx,repair_limit=0)
    c=dict(record_type="coverage",market=m,**cov,setup_hours=0,hour_bars=0,confirm_unknown=0,raw_buy=0,episodes=0)
    if not by:return [],c
    oldest=min(by);possible=[]
    for t in range(start,cut,H):
        if oldest+S>t-14*D:continue
        b=(t-H-anchor)//S*S+anchor
        why,s=ctx["trend21setup"](by,b,S)
        if s:possible.append(t)
    c["setup_hours"]=len(possible)
    if not possible:return [],c
    early=min(possible)-40*H
    raw=validmap(ctx["candles"](m,60,cut,200,pages=math.ceil((cut-early)/H/200)),ctx)
    c["hour_bars"]=len(raw);rows=[];next_allowed=0
    for t in possible:
        if not seq(raw,t,4):c["confirm_unknown"]+=1;continue
        why,s=ctx["trend20signal"](raw,by,t,"T415",anchor)
        if why!="BUY":continue
        c["raw_buy"]+=1
        selected=t>=next_allowed
        if selected:next_allowed=t+D;c["episodes"]+=1
        z=dict(record_type="detail",market=m,ts=t,time=ctx["iso"](t),selected=selected,**feat(raw,btc,t,s,ctx,by,anchor),**outcome(raw,t,cut))
        if selected:z.update(fine_audit(m,raw,t,cut,ctx))
        rows.append(z)
    c["fine5_ok"]=sum(r.get("fine5_status")=="ok" for r in rows)
    c["fine15_ok"]=sum(r.get("fine15_status")=="ok" for r in rows)
    return rows,c
def summarize(rows,start,cut):
    out=[]
    for scope in ("ALL","EARLY","LATE"):
        split=start+(cut-start)//3*2
        base=[r for r in rows if r["selected"] and (scope=="ALL" or (r["ts"]<split)==(scope=="EARLY"))]
        for key in ("BASE",*RULES,*COMBOS):
            groups=("ALL",) if key=="BASE" else ("PASS","FAIL","UNKNOWN")
            for group in groups:
                rs=base if key=="BASE" else [r for r in base if r["pass_"+key] is (True if group=="PASS" else False if group=="FAIL" else None)]
                z=dict(record_type="summary",scope=scope,rule=key,group=group,signals=len(rs),base_signals=len(base),markets=len({r["market"] for r in rs}))
                for n in (4,12,24):
                    ok=[r for r in rs if "net"+str(n) in r];v=[r["net"+str(n)] for r in ok]
                    z.update({"valid"+str(n):len(ok),"mean"+str(n):statistics.fmean(v) if v else None,"median"+str(n):med(v),
                      "win"+str(n):100*sum(x>0 for x in v)/len(v) if v else None,
                      "hit1_"+str(n):sum(r["peak"+str(n)]>=1 for r in ok),"low1_"+str(n):sum(r["low"+str(n)]<=-1 for r in ok),
                      "low3_"+str(n):sum(r["low"+str(n)]<=-3 for r in ok)})
                z["ambiguous4"]=sum(r.get("first4")=="AMBIGUOUS" for r in rs)
                v=[r["first4_net"] for r in rs if r.get("first4_net") is not None]
                z.update(first_valid=len(v),first_mean=statistics.fmean(v) if v else None,first_win=100*sum(x>0 for x in v)/len(v) if v else None)
                for k in ("5","15"):
                    pref="fine"+k+"_";checked=[r for r in rs if r.get(pref+"status")=="ok"]
                    v=[r[pref+"net"] for r in checked if r.get(pref+"net") is not None]
                    con=[r[pref+"conservative"] for r in checked]
                    z.update({pref+"checked":len(checked),pref+"valid":len(v),pref+"mean":statistics.fmean(v) if v else None,
                        pref+"conservative_mean":statistics.fmean(con) if con else None,
                        pref+"ambiguous":sum(r.get(pref+"hit")=="AMBIGUOUS" for r in checked),
                        pref+"target":sum(r.get(pref+"hit") in ("TARGET","TARGET_GAP") for r in checked),
                        pref+"stop":sum(r.get(pref+"hit") in ("STOP","STOP_GAP") for r in checked)})
                for k in ("5","15"):
                    lows=[r["low"+k+"min_pct"] for r in rs if "low"+k+"min_pct" in r]
                    z.update({"early"+k+"_valid":len(lows),"early"+k+"_low1":sum(v<=-1 for v in lows)})
                out.append(z)
    return out
def run(ctx,days,mode):
    begin=time.monotonic()
    try:
        end=int(ctx["now"]().timestamp());p4=ctx["candles"]("KRW-BTC",240,end,8,latest=True);ph=ctx["candles"]("KRW-BTC",60,end,8,latest=True)
        if len(p4)<2 or len(ph)<2:raise ValueError("BTC 봉 경계 부족")
        anchor=p4[-1][0]%S;ha=ph[-1][0]%H
        if anchor%H!=ha:raise ValueError("시간봉 경계 불일치")
        cut=(end-ha)//H*H+ha;start=cut-days*D
        btc=validmap(ctx["candles"]("KRW-BTC",60,cut,200,pages=math.ceil((days*24+40)/200)),ctx)
        if cut-H not in btc:raise ValueError("BTC 완료봉 부족")
        markets=sorted({r["market"] for r in ctx["api"]("market/all") if r["market"].startswith("KRW-") and r["market"][4:] not in ctx["STABLE"] and r["market"]!="KRW-BTC"})
        total=len(markets)
        if mode=="sample" and total>80:markets=[markets[i*total//80] for i in range(80)]
        if not markets:raise ValueError("시장 목록 없음")
        patch(phase="4h 후보 → 1h 신호 → 5m/15m 체결순서 검증",total=len(markets),universe=len(markets),days=days,mode=mode)
        rows=[];coverage=[];errors=[]
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs={pool.submit(evaluate,m,start,cut,anchor,btc,ctx):m for m in markets}
            for f in as_completed(jobs):
                m=jobs[f]
                try:rr,c=f.result();rows.extend(rr);coverage.append(c)
                except Exception as e:errors.append(dict(record_type="error",market=m,error=repr(e)))
                with LOCK:STATE["done"]+=1;STATE["error_count"]=len(errors)
        rows.sort(key=lambda r:(r["ts"],r["market"]));summary=summarize(rows,start,cut)
        meta=dict(record_type="settings",version=VERSION,days=days,mode=mode,universe=len(markets),total_universe=total,start=ctx["iso"](start),end=ctx["iso"](cut),raw_signals=len(rows),selected_signals=sum(r["selected"] for r in rows),fee_roundtrip_pct=.08,notes="Native 4h T415 and hourly confirmation. First base BUY per market per 24h; filter pass/fail/unknown on same episodes; not independent strategy replay. Causal indicators; 36 contiguous hourly bars for RSI/MACD. Candle shapes use >=0.3% high-low/open range; doji body <=10%; lower wick >=50%, >=2x body, close location >=65%; dragonfly and gravestone variants; preceding 1h and 4h exclude confirmation hour. 5m/15m first-hit audit on selected episodes, full 4h hourly OHLCV checksum; no imputation; ambiguity conservative -1 proxy; 4h wick thresholds 50/60/70, prior six 4h volume 1.5x, trailing 42 4h low distance <=1%; chase thresholds 1/2/3. Next hourly open; fixed 4/12/24h closes; no slippage; current listings; 14d observed history. +1/-1 net first hit with same-bar ambiguity excluded and gaps at opening proxy.")
        defs=[dict(record_type="rule",rule=k,label=label) for k,(label,_) in RULES.items()]+[dict(record_type="rule",rule=k,label=" + ".join(v)) for k,v in COMBOS.items()]
        allrows=[meta]+defs+summary+rows+coverage+errors
        fields=list(dict.fromkeys(k for r in allrows for k in r));b=io.StringIO();w=csv.DictWriter(b,fieldnames=fields);w.writeheader();w.writerows(allrows)
        name="BITHUMB_SCALP_REVERSE_V0_3_"+str(days)+"D_"+mode.upper()+"_"+ctx["now"]().astimezone(ctx["KST"]).strftime("%Y%m%d%H%M")+".csv"
        patch(status="done",phase="완료",summary=summary,meta=meta,errors=errors,error_count=len(errors),csv_bytes=("\ufeff"+b.getvalue()).encode(),csv_name=name,elapsed=round(time.monotonic()-begin,1))
    except Exception as e:patch(status="error",phase="실패",errors=[dict(error=repr(e))],error_count=1)
def start(ctx,days,mode):
    with LOCK:
        if STATE["status"]=="running":return False
        STATE.clear();STATE.update(status="running",phase="준비",done=0,total=0,summary=[],errors=[],error_count=0,scan_id=str(time.time_ns()))
    threading.Thread(target=run,args=(ctx,days,mode),daemon=True).start();return True
HTML=r"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BITHUMB SCALP REVERSE V0.3</title><style>
*{box-sizing:border-box}[hidden]{display:none!important}body{max-width:900px;margin:auto;padding:14px;background:#f5f8f7;color:#172a23;font:14px/1.6 system-ui}section{background:white;border:1px solid #d7e3dd;border-radius:12px;margin:12px 0;padding:14px}h1{font-size:23px}h2{font-size:17px}small{display:block;color:#53645d}button,a,select{font:inherit;border:1px solid #a8bfb3;border-radius:8px;padding:10px;background:white;color:#176345;text-decoration:none;display:inline-block;margin:4px 0}button{background:#176345;color:white;width:100%}button:disabled{opacity:.5}progress{width:100%}pre{white-space:pre-wrap;color:#b33b39}.scroll{overflow:auto}table{border-collapse:collapse;white-space:nowrap;width:100%;font-size:12px}td,th{padding:7px;border-bottom:1px solid #ddd;text-align:right}td:first-child,th:first-child{text-align:left}</style>
<h1>BITHUMB SCALP REVERSE V0.3</h1><small>기존 단타 T415 BUY 역추적 · 아랫꼬리 세분화 · 5m/15m 검증 · 자동 주문 없음</small><a href="/live29">← 통합 LIVE</a>
<section><label>기간 <select id="days"><option value="30">30일</option><option value="90">90일</option></select></label> <label>대상 <select id="mode"><option value="sample">80종목</option><option value="all">전체 KRW 알트</option></select></label><button id="go">단타 BUY 역추적 시작</button><p id="phase">대기</p><progress id="bar" max="1" value="0"></progress><p id="info"></p><pre id="errors"></pre><small>기존 T415의 매 시간 BUY 재현. 4h 음봉 15/20 선별 후 필요한 종목만 1h 수집. 같은 종목 최초 BUY 이후 24h 중복 제거, 원시 신호도 CSV 기록. 필터 충족/실패/미확인 비교, 독립 포트폴리오 아님. RSI/MACD는 연속 완료 36봉 필요. 다음 1h 시가 기준, 왕복 0.08%, 4/12/24h 가격 및 +1%/-1% 순수익 첫 도달(동일 봉 양쪽 도달은 미확인). 현재 상장 종목·14일 이전 관측 봉 필요. 슬리피지 없음. 실제 수익 보장 아님. 도지: 몸통 10% 이하, 긴 아랫꼬리: 전체 범위 50% 이상·몸통 2배 이상·종가 상위 35%. 봉 변동폭 0.3% 미만 제외. 돌파 직전 1봉·3봉 및 돌파 시작 전 완료 4시간봉 3개 비교. 잠자리형·비석형 도지 및 4h 아랫꼬리 50/60/70%, 발생 거래량 직전 6봉 평균 1.5배, 최근 7일 저점 1% 이내, 돌파 1/2/3% 제한을 비교. 중복 제거 BUY만 5분봉 4시간 구간 수집; 15분봉은 5분봉 합성 또는 원본 재조회. 1시간봉 OHLCV와 일치하고 완전한 경우만 순서 평가. 동봉 모호 시 손절 가정 평균 별도 표시.</small></section>
<section><h2>지표별 결과</h2><label>기간 구분 <select id="scope"><option>ALL</option><option>EARLY</option><option>LATE</option></select></label> <label>평가 <select id="h"><option>4</option><option>12</option><option>24</option></select>시간</label><div class="scroll"><table id="summary"></table></div><small>PASS/FAIL/UNKNOWN 모두 CSV. 화면은 BASE/PASS만 표시. EARLY는 앞 2/3, LATE는 뒤 1/3. 같은 기간 내 탐색이며 독립 검증 아님. 첫 도달 평균은 4h +1/-1 규칙, 모호한 봉 제외.</small><a id="csv" hidden>전체 CSV 받기</a></section>
<script>
const $=x=>document.getElementById(x),labels={BASE:'기존 BUY',DEPTH:'실질 하락',VOL:'거래량 2배',BODY:'돌파봉 품질',CHASE:'추격 제한',MA:'SMA5 회복',RSI:'RSI 상승',MACD:'MACD 개선',RS:'BTC 대비 강세',LIQ:'거래대금',ATR:'ATR 몸통',LOW:'저점 상승',BTC:'BTC 상승',PRICE:'가격 조합',FLOW:'거래 조합',TREND:'추세 조합',MIX:'혼합 조합',DOJI1:'직전 도지',DOJI3:'3봉 내 도지',WICK1:'직전 긴 아랫꼬리',WICK3:'3봉 내 긴 아랫꼬리',DRAGON:'잠자리형 도지',GRAVE:'비석형 도지',WICK4:'4h 긴 아랫꼬리',DOJI4:'4h 도지',WICK_CONFIRM:'돌파봉 아랫꼬리',WICK_HOLD:'아랫꼬리 저점 유지·고가 돌파',WICK_LOW:'저점 부근 아랫꼬리',WICK_VOL:'아랫꼬리+거래량',WICK_MA:'저점 유지+이평',DOJI_MA:'도지+이평',WICK_BODY:'아랫꼬리+돌파 품질',W60:'4h 꼬리 60%',W70:'4h 꼬리 70%',W4VOL:'4h 꼬리+거래량',W4LOW:'4h 꼬리+7일 저점',W4JOINT:'동일 꼬리 저점+거래량',ENGULF:'도지 후 장악형',CH1:'돌파 1% 이하',CH2:'돌파 2% 이하'};let data=[],loaded=null,busy=false,starting=false;
const f=v=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(2):'—';
function table(id,heads,rows){let h=$(id);h.replaceChildren();for(let [i,r] of [heads,...rows].entries()){let tr=document.createElement('tr');for(let v of r){let c=document.createElement(i?'td':'th');c.textContent=v??'—';tr.append(c)}h.append(tr)}}
function draw(){let k=$('h').value;table('summary',['조건','충족/전체','유효','평균 순%','중앙 순%','수익 비율%','+1% 도달','-1% 하락','-3% 하락','4h 첫도달 유효','4h 첫도달 평균%','동봉 모호','5m 검증','5m 보수 평균%','15m 검증','15m 보수 평균%','5분내 -1%/유효','15분내 -1%/유효'],data.filter(r=>r.scope===$('scope').value&&r.group!=='FAIL'&&r.group!=='UNKNOWN').map(r=>[labels[r.rule]||r.rule,r.signals+'/'+r.base_signals,r['valid'+k],f(r['mean'+k]),f(r['median'+k]),f(r['win'+k]),r['hit1_'+k],r['low1_'+k],r['low3_'+k],r.first_valid,f(r.first_mean),r.ambiguous4,r.fine5_checked,f(r.fine5_conservative_mean),r.fine15_checked,f(r.fine15_conservative_mean),r.early5_low1+"/"+r.early5_valid,r.early15_low1+"/"+r.early15_valid]))}
$('scope').onchange=$('h').onchange=draw;
function opts(){$('mode').options[1].disabled=$('days').value==='90';if($('mode').options[1].disabled)$('mode').value='sample'}
$('days').onchange=opts;opts();
async function poll(){if(busy||starting)return;busy=true;try{let r=await fetch('/scalpreverse03/status',{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);let s=await r.json();$('go').disabled=$('days').disabled=$('mode').disabled=s.status==='running';$('phase').textContent=s.phase+' '+s.done+'/'+s.total;$('bar').max=Math.max(1,s.total);$('bar').value=s.done;$('info').textContent=s.universe?'대상 '+s.universe+' · 오류 '+(s.error_count||0)+' · '+(s.elapsed??'—')+'초':'';$('errors').textContent=(s.error_preview||[]).map(e=>(e.market||'')+' '+e.error).join('\n');if(s.status==='done'&&loaded!==s.scan_id){let rr=await fetch('/scalpreverse03/results',{cache:'no-store'});if(!rr.ok)throw Error('결과 HTTP '+rr.status);let d=await rr.json();if(d.scan_id!==s.scan_id)return;loaded=s.scan_id;data=d.summary;draw();$('csv').href='/scalpreverse03/csv?scan_id='+encodeURIComponent(loaded);$('csv').hidden=false;$('info').textContent+=' · 원시 BUY '+d.meta.raw_signals+' · 중복 제거 '+d.meta.selected_signals}}catch(e){$('phase').textContent='연결 오류: '+e.message}finally{busy=false}}
$('go').onclick=async()=>{if(starting||busy)return;starting=true;$('go').disabled=true;try{let r=await fetch('/scalpreverse03/start?mode='+$('mode').value+'&days='+$('days').value,{method:'POST'});if(!r.ok||!(await r.json()).started)throw Error('검색 실행 중');loaded=null;$('csv').hidden=true;$('summary').replaceChildren()}catch(e){$('phase').textContent=e.message}finally{starting=false;poll()}};poll();setInterval(poll,2000);
</script></html>"""
def handle(h,u,ctx,post=False):
    p=u.path
    if not(p=="/scalpreverse03" or p.startswith("/scalpreverse03/")):return False
    q=parse_qs(u.query)
    if post and p=="/scalpreverse03/start":
        mode=q.get("mode",["sample"])[0];days=q.get("days",["30"])[0]
        if mode not in ("all","sample") or days not in ("30","90") or (days=="90" and mode=="all"):h.js({"error":"invalid options"},400)
        else:h.js({"started":start(ctx,int(days),mode)})
    elif not post and p=="/scalpreverse03":h.send(HTML,"text/html; charset=utf-8")
    elif not post and p=="/scalpreverse03/status":
        with LOCK:
            d={k:v for k,v in STATE.items() if k not in ("summary","details","errors","csv_bytes","meta")};d["error_preview"]=STATE["errors"][:8]
        h.js(d)
    elif not post and p=="/scalpreverse03/results":
        with LOCK:d=dict(scan_id=STATE.get("scan_id"),summary=STATE["summary"],meta=STATE.get("meta",{}))
        h.js(d)
    elif not post and p=="/scalpreverse03/csv":
        with LOCK:
            ok=STATE["status"]=="done" and q.get("scan_id",[""])[0]==STATE.get("scan_id");b=STATE.get("csv_bytes");name=STATE.get("csv_name")
        if not ok or not b:h.js({"error":"scan again"},409)
        else:h.send(b,"text/csv; charset=utf-8",filename=name)
    else:h.js({"error":"not found"},404)
    return True
