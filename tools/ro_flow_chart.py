#!/usr/bin/env python3
"""Candlestick chart with CRE Money Flow markers, inside the Money Flow section of ro-signals.html.

    python3 tools/ro_flow_chart.py        (tools/ro_signals_skin.py also calls inject())

What it adds (display only; idempotent):
  * a chart block at the top of the Money Flow section, under the token buttons. The existing Money Flow
    chart, LMI verdict, KPIs, wallet tables and notes stay as they are, below it;
  * one read-only export line inside the page's Money Flow script:
        window.CRE_MF = {ORDER, D0, N, PX, FL, LMI, SIG, stateOf, whaleMarks}
    SIG is the page's own FL-001 output (sig()), stateOf() is the page's own stOf() (LMI 2.0 state per day,
    with its DIS/DISU display split), whaleMarks() is the page's own marks() as drawn in its 180-day view.
    Nothing is recomputed here and no rule, threshold or verdict changes;
  * TradingView Lightweight Charts 4.2.3 from jsDelivr (pinned, with SRI), Apache-2.0.

Data in the browser (no backend, no key):
  * pools  GET api.geckoterminal.com/api/v2/networks/robinhood/tokens/{contract}/pools
           the token's pool is chosen among pools where it is the base token, by sqrt(reserve_usd x volume_24h)
           (liquidity and activity together), not by API order;
  * candles GET .../pools/{pool}/ohlcv/{hour|day}?aggregate=1&limit=1000&currency=usd&token=base
           1H, 4H (hour, aggregate=4) and 24H are GeckoTerminal's own candles; nothing is aggregated here.
           Periods with no trades have no candle and none is invented;
  * LIVE   the existing live-price panel (tools/ro_live_price.py) publishes window.RO_LIVE and a 'ro-live'
           event after each of its refreshes; the chart only listens. No second poller.

Signal time: every Money Flow observation is daily and belongs to a UTC day i (D0 + i days). Its timestamp is
that day's UTC close (24:00). It is drawn on the candle that contains the close instant: the day's candle on
24H, the 23:00 candle on 1H, the 20:00 candle on 4H. If that candle does not exist (no trades, or
before the pool's history), the signal is listed, not moved to a neighbouring candle.
"""
import json, pathlib, re, sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
P = ROOT / 'ro-signals.html'
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import ro_live_price  # noqa: E402  (same token/contract source of truth as the live panel)

LW_URL = 'https://cdn.jsdelivr.net/npm/lightweight-charts@4.2.3/dist/lightweight-charts.standalone.production.js'
LW_SRI = 'sha384-stKllnUqA9AD0gsKCuUtf5XlqAW7PwIgDagoNsTWkjkBmJ/GZ/uHTgEBxdLV2VSK'

EXPORT_ANCHOR = 'window.MFSIG={};ORDER.forEach(t=>window.MFSIG[t]=SIG[t][N-1]);'
EXPORT = ('/*ro-fc-export*/window.CRE_MF=Object.freeze({ORDER,D0,N,PX,FL,LMI,SIG,'
          'stateOf:(t,i)=>{const k=tok;tok=t;try{return stOf(i)}finally{tok=k}},'
          'whaleMarks:t=>{const r=rng;rng=180;try{return marks(FL[t],0)}finally{rng=r}}});')

ANCHOR = '<div class="mf-days" id="mf-days"></div>'

CSS = r'''<style id="ro-fc-css">
/* Money Flow candlestick chart (tools/ro_flow_chart.py) — display only */
#ro-fc{margin:10px 0 14px;border:1px solid var(--line);border-radius:14px;background:var(--panel2);padding:12px 12px 10px}
#ro-fc .fc-hd{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px;justify-content:space-between}
#ro-fc .fc-ti{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 10px;min-width:0}
#ro-fc .fc-ti b{font-size:15px;font-weight:800}
#ro-fc .fc-pool{font:12px var(--mono);color:var(--muted);overflow-wrap:anywhere}
#ro-fc .fc-r{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
#ro-fc .fc-live{display:inline-flex;align-items:center;gap:6px;font:12px var(--mono);border:1px solid var(--line);border-radius:999px;padding:4px 10px;background:var(--panel)}
#ro-fc .fc-live .bd{font-weight:700;letter-spacing:.05em;font-size:11px}
#ro-fc .fc-live.live .bd{color:var(--green)}#ro-fc .fc-live.old .bd{color:var(--amber)}#ro-fc .fc-live.err .bd{color:var(--red)}#ro-fc .fc-live.wait .bd{color:var(--muted)}
#ro-fc .fc-ohlc{font:11.5px/1.5 var(--mono);color:var(--muted);margin:8px 2px 4px;min-height:1.5em;overflow-wrap:anywhere}
#ro-fc .fc-ohlc b{color:var(--text);font-weight:500}
#ro-fc .fc-ohlc .up{color:var(--green)}#ro-fc .fc-ohlc .dn{color:var(--red)}
#ro-fc .fc-box{position:relative;height:440px;border-radius:10px;overflow:hidden;background:var(--panel)}
#ro-fc .fc-c{position:absolute;inset:0}
#ro-fc .fc-msg{position:absolute;inset:0;display:none;align-items:center;justify-content:center;text-align:center;padding:20px;font-size:13px;color:var(--muted);background:color-mix(in srgb,var(--panel) 88%,transparent);z-index:3}
#ro-fc .fc-msg.on{display:flex}
#ro-fc .fc-msg button,#ro-fc .fc-more{margin-top:8px;border:1px solid var(--line);background:var(--panel2);color:var(--text);border-radius:999px;padding:5px 12px;font-size:12px;cursor:pointer}
#ro-fc .fc-lg{display:flex;flex-wrap:wrap;gap:6px 14px;margin:10px 2px 2px;font-size:12px;color:var(--muted);align-items:center}
#ro-fc .fc-lg label{display:inline-flex;align-items:center;gap:6px;cursor:pointer}
#ro-fc .fc-lg i{display:inline-block;width:10px;height:10px;border-radius:2px;vertical-align:-1px}
#ro-fc .fc-lg i.c{border-radius:50%}
#ro-fc .fc-lg .k{display:inline-flex;align-items:center;gap:4px}
#ro-fc .fc-note{font-size:12px;color:var(--muted);margin:6px 2px 0}
#ro-fc .fc-note p{margin:3px 0}
#ro-fc details.fc-list{margin:8px 2px 0;font-size:12.5px}
#ro-fc details.fc-list summary{cursor:pointer;color:var(--text);font-weight:600}
#ro-fc .fc-list ul{list-style:none;margin:6px 0 0;padding:0;max-height:240px;overflow:auto;border-top:1px solid var(--line)}
#ro-fc .fc-list li{display:flex;gap:8px;align-items:center;padding:5px 2px;border-bottom:1px solid var(--line)}
#ro-fc .fc-list li button{border:0;background:none;color:var(--text);text-align:left;padding:0;cursor:pointer;font:inherit;display:flex;gap:8px;align-items:center;flex:1;min-width:0}
#ro-fc .fc-list li .d{font:12px var(--mono);color:var(--muted);flex:none}
#ro-fc .fc-list li .s{font:11px var(--mono);color:var(--muted);flex:none}
#ro-fc .fc-list li .s.no{color:var(--amber)}
#ro-fc .fc-det{margin-top:10px;border:1px solid var(--line);border-radius:12px;background:var(--panel);padding:12px 14px;font-size:13px}
#ro-fc .fc-det[hidden]{display:none}
#ro-fc .fc-det .x{float:right;border:1px solid var(--line);background:var(--panel2);color:var(--text);border-radius:999px;padding:2px 10px;cursor:pointer}
#ro-fc .fc-det h4{margin:0 0 6px;font-size:14px}
#ro-fc .fc-ev{border-top:1px solid var(--line);padding:8px 0}
#ro-fc .fc-ev:first-of-type{border-top:0}
#ro-fc .fc-ev .h{display:flex;flex-wrap:wrap;gap:6px 10px;align-items:center}
#ro-fc .fc-ev .tag{font:11px var(--mono);border-radius:999px;padding:2px 8px;color:#fff}
#ro-fc .fc-ev .cl{font-size:11.5px;color:var(--muted)}
#ro-fc .fc-ev.hi{background:color-mix(in srgb,var(--text) 5%,transparent);border-radius:8px;padding:8px}
#ro-fc .fc-det dl{display:grid;grid-template-columns:minmax(150px,max-content) 1fr;gap:3px 14px;margin:6px 0 0}
#ro-fc .fc-det dt{color:var(--muted)}#ro-fc .fc-det dd{margin:0;font-family:var(--mono);font-size:12.5px;overflow-wrap:anywhere}
#ro-fc .fc-det .pos{color:var(--green)}#ro-fc .fc-det .neg{color:var(--red)}
#ro-fc .fc-src{font-size:11.5px;color:var(--muted);margin-top:6px}
@media (max-width:640px){#ro-fc{padding:10px 8px}#ro-fc .fc-box{height:340px}#ro-fc .fc-det dl{grid-template-columns:1fr}#ro-fc .fc-det dt{margin-top:4px}}
</style>
'''

HTML = '''<div id="ro-fc" aria-labelledby="fc-h">
<div class="fc-hd"><div class="fc-ti"><b id="fc-h">Biểu đồ nến</b><span class="fc-pool" id="fc-pool">…</span></div>
<div class="fc-r"><span class="fc-live wait" id="fc-live" role="status"><span class="bd">LIVE</span><span class="v">…</span></span>
<div class="mf-seg" id="fc-tf" role="group" aria-label="Khung nến"><button type="button" data-f="1H" aria-pressed="false">1H</button><button type="button" data-f="4H" aria-pressed="false">4H</button><button type="button" data-f="24H" aria-pressed="true">24H</button></div></div></div>
<div class="fc-ohlc" id="fc-ohlc" aria-live="off"></div>
<div class="fc-box"><div class="fc-c" id="fc-c" role="img" aria-label="Biểu đồ nến và tín hiệu Money Flow"></div><div class="fc-msg" id="fc-msg"></div></div>
<div class="fc-lg" id="fc-lg"></div>
<div class="fc-note" id="fc-note"></div>
<details class="fc-list" id="fc-list"><summary></summary><ul></ul></details>
<div class="fc-det" id="fc-det" hidden aria-live="polite"></div>
</div>
'''

JS = r'''<script id="ro-fc-js">
/* Money Flow candlestick chart (tools/ro_flow_chart.py). DISPLAY ONLY: reads window.CRE_MF (the page's own Money
   Flow data and rule outputs) and window.RO_LIVE (the live-price panel). Writes only into #ro-fc. */
(function(){
  const box=document.getElementById('ro-fc'); if(!box) return;
  const ADDR=__ADDR__;
  const GT='https://api.geckoterminal.com/api/v2/networks/robinhood';
  const EN=(()=>{ try{ const u=new URLSearchParams(location.search).get('lang'); if(u) return u==='en'; return localStorage.getItem('cre-lang')==='en'; }catch(e){ return false; } })();
  const TT=(vi,en)=>EN?en:vi;
  const $=id=>document.getElementById(id), esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const MF=()=>window.CRE_MF;
  // every view uses GeckoTerminal's own candles (hour/1, hour/4, day/1): nothing is aggregated or invented here
  const TF={'1H':{src:'hour',agg:1,sec:3600},'4H':{src:'hour',agg:4,sec:14400},'24H':{src:'day',agg:1,sec:86400}};
  const tfKey=f=>TF[f].src+TF[f].agg;
  // marker look per kind; names are the page's own (Money Flow legend); kind = signal / warning / observation
  const KIND={
    WB:{g:'W',pos:'belowBar',shape:'arrowUp',col:'green',txt:'W',name:TT('Cá voi mua ròng','Whale net buy'),cls:TT('Quan sát','Observation')},
    WS:{g:'W',pos:'aboveBar',shape:'arrowDown',col:'red',txt:'W',name:TT('Cá voi bán ròng','Whale net sell'),cls:TT('Quan sát','Observation')},
    GEN:{g:'L',pos:'belowBar',shape:'circle',hex:'#1f9e6e',txt:'ACC',name:TT('Tích luỹ có xác nhận','Confirmed accumulation'),cls:'LMI 2.0'},
    ABS:{g:'L',pos:'belowBar',shape:'circle',hex:'#7f6fd8',txt:'ABS',name:TT('Hấp thụ','Absorption'),cls:'LMI 2.0'},
    TRAP:{g:'L',pos:'aboveBar',shape:'circle',hex:'#d08a12',txt:'TRAP',name:TT('Mua đuổi mắc kẹt','Buy trap'),cls:'LMI 2.0'},
    DIS:{g:'L',pos:'aboveBar',shape:'circle',hex:'#ef8a5a',txt:'DIST',name:TT('Phân phối','Distribution'),cls:'LMI 2.0'},
    DISU:{g:'L',pos:'aboveBar',shape:'circle',hex:'#e0474c',txt:'DIST↑',name:TT('Phân phối (giá tăng)','Distribution (price up)'),cls:'LMI 2.0'},
    FLG:{g:'F',pos:'belowBar',shape:'arrowUp',col:'blue',txt:TT('XANH','GREEN'),mt:'FL',name:TT('XANH','GREEN'),cls:TT('Tín hiệu FL-001','FL-001 signal')},
    FLR:{g:'F',pos:'aboveBar',shape:'square',hex:'#c03c8c',txt:TT('ĐỎ','RED'),mt:'FL',name:TT('ĐỎ','RED'),cls:TT('Cảnh báo FL-001','FL-001 warning')}};
  const GROUPS=[['L',TT('Dòng tiền LMI 2.0','LMI 2.0 flow state')],['F','FL-001'],['W',TT('Cá voi','Whales')]];
  const VN={GEN:TT('Tích luỹ có xác nhận','Confirmed accumulation'),ABS:TT('Hấp thụ','Absorption'),DIS:TT('Phân phối','Distribution'),TRAP:TT('Mua đuổi mắc kẹt','Buy trap'),NC:TT('Chưa xác nhận','No confirmation'),NA:TT('Chưa tính','Not computed')};
  const show={L:true,F:true,W:true};
  let tf='24H', tok=null, chart=null, cs=null, vs=null, liveLine=null, seq=0, booted=false, theme=null;
  let bars=[], byT=new Map(), groups=new Map(), evs=[], place=new Map(), detKey=null;
  const cache={};

  // ── formatting (display only; times shown in UTC like the rest of the page) ──
  const p2=n=>String(n).padStart(2,'0');
  const dUTC=s=>{const d=new Date(s*1000);return p2(d.getUTCDate())+'/'+p2(d.getUTCMonth()+1)+'/'+d.getUTCFullYear()};
  const hUTC=s=>{const d=new Date(s*1000);return p2(d.getUTCHours())+':'+p2(d.getUTCMinutes())};
  const tLabel=s=>tf==='24H'?dUTC(s):dUTC(s)+' '+hUTC(s);
  const fmtP=p=>{ if(!(p>0)) return p===0?'0':''; if(p>=1) return p.toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:4});
    let s=Number(p.toPrecision(4)).toString(); if(/e/i.test(s)) s=p.toFixed(12).replace(/0+$/,''); return s; };
  const fmtV=v=>v>=1e6?'$'+(v/1e6).toFixed(2)+'M':v>=1e3?'$'+(v/1e3).toFixed(1)+'k':'$'+Math.round(v);
  const usdk=k=>{const a=Math.abs(k);return(k<0?'−':k>0?'+':'')+'$'+(a>=1000?(a/1000).toFixed(a>=10000?0:1)+'M':a>=1?a.toFixed(a>=100?0:1)+'k':Math.round(a*1000))};
  const usdk0=k=>usdk(k).replace(/^\+/,'');
  const pc=v=>v==null?'—':(v>=0?'+':'−')+Math.abs(v*100).toFixed(1)+'%', pp=v=>v==null?'—':Math.round(v*100)+'%';
  const dayStr=(M,i)=>{const d=new Date(M.D0+i*864e5);return p2(d.getUTCDate())+'/'+p2(d.getUTCMonth()+1)+'/'+d.getUTCFullYear()};

  function colors(){ const cs_=getComputedStyle(document.documentElement), v=n=>(cs_.getPropertyValue(n)||'').trim();
    return {panel:v('--panel')||'#101827',text:v('--text')||'#eaf2ff',muted:v('--muted')||'#8091ad',line:v('--line')||'rgba(158,181,220,.15)',
      green:v('--green')||'#72e3a6',red:v('--red')||'#ff6c78',blue:v('--blue')||'#6da9ff',amber:v('--amber')||'#ffbf69',dim:v('--dim')||'#53647f'}; }
  const alpha=(c,a)=>{const m=/^#([0-9a-f]{6})$/i.exec(c);if(!m)return c;const n=parseInt(m[1],16);return`rgba(${n>>16},${n>>8&255},${n&255},${a})`};
  const kcol=k=>KIND[k].hex||theme[KIND[k].col];

  function msg(html,on=true){ const m=$('fc-msg'); m.innerHTML=html; m.classList.toggle('on',on); }

  // ── network ──
  // free tier: requests go one at a time, ≥ 1 s apart, and nothing is sent for 15 s after a failure (a 429 reaches
  // the browser as a network error, so every failure is treated as a possible rate limit)
  let gate=Promise.resolve(), coolUntil=0, lastAt=0;
  const sleep=ms=>new Promise(r=>setTimeout(r,ms));
  function gt(path,alive){ const run=gate.then(async()=>{ const w=Math.max(coolUntil,lastAt+1000)-Date.now(); if(w>0) await sleep(w);
      if(alive&&!alive()) throw new Error('superseded');   // the view changed while this request waited: not sent
      lastAt=Date.now();
      try{ return await gt1(path); } catch(e){ coolUntil=Date.now()+15000; throw e; } });
    gate=run.catch(()=>{}); return run; }
  async function gt1(path){
    const ctl=new AbortController(), t=setTimeout(()=>ctl.abort(),20000);
    try{ const r=await fetch(GT+path,{headers:{Accept:'application/json'},signal:ctl.signal});
      if(!r.ok) throw new Error(r.status===429?TT('GeckoTerminal đang giới hạn tốc độ (HTTP 429)','GeckoTerminal rate limit (HTTP 429)'):'HTTP '+r.status);
      return await r.json(); }
    catch(e){ if(e&&e.name==='AbortError') throw new Error(TT('hết thời gian chờ','timed out'));
      if(e instanceof TypeError) throw new Error(TT('không kết nối được GeckoTerminal (mạng hoặc giới hạn tốc độ)','could not reach GeckoTerminal (network or rate limit)'));
      throw e; }
    finally{ clearTimeout(t); }
  }
  async function pickPool(sym,alive){
    const a=ADDR[sym], id=('robinhood_'+a).toLowerCase();
    const j=await gt('/tokens/'+a+'/pools?page=1',alive);
    const ps=(j.data||[]).map(p=>{ const x=p.attributes||{}, r=p.relationships||{}, rid=k=>(((r[k]||{}).data||{}).id||'').toLowerCase(), tx=(x.transactions||{}).h24||{};
      return {addr:x.address,name:x.name,dex:rid('dex'),res:+x.reserve_in_usd||0,vol:+((x.volume_usd||{}).h24)||0,tx:(tx.buys||0)+(tx.sells||0),created:x.pool_created_at,base:rid('base_token')===id}; });
    const c=ps.filter(p=>p.base&&p.addr&&p.res>=1000);
    if(!c.length) return {none:true,n:ps.length};
    c.forEach(p=>p.score=Math.sqrt(p.res*Math.max(0,p.vol)));
    c.sort((x,y)=>(y.score-x.score)||(y.res-x.res)||(y.tx-x.tx));
    return Object.assign({},c[0],{n:ps.length,nc:c.length});
  }
  async function ohlcv(pool,f,before,alive){
    const j=await gt('/pools/'+pool+'/ohlcv/'+TF[f].src+'?aggregate='+TF[f].agg+'&limit=1000&currency=usd&token=base'+(before?'&before_timestamp='+before:''),alive);
    const L=((((j||{}).data||{}).attributes||{}).ohlcv_list)||[];
    return {raw:L.length,list:L.map(r=>({t:+r[0],o:+r[1],h:+r[2],l:+r[3],c:+r[4],v:+r[5]})).filter(b=>isFinite(b.t)&&b.o>0&&b.h>0&&b.l>0&&b.c>0&&b.v>=0)};
  }
  const merge=(a,b)=>{ const m=new Map(); a.concat(b).forEach(x=>m.set(x.t,x)); return [...m.values()].sort((x,y)=>x.t-y.t); };

  // ── candles: native or exact UTC aggregates ──
    // the candle that contains instant x (candles keep GeckoTerminal's own start times); null if none does
  function candleAt(x){ let lo=0,hi=bars.length-1,k=-1; while(lo<=hi){ const m=(lo+hi)>>1; if(bars[m].t<=x){ k=m; lo=m+1; } else hi=m-1; }
    return k>=0&&x<bars[k].t+TF[tf].sec?bars[k].t:null; }
  function build(D,f){
    const F=TF[f], now=Date.now()/1000;
    return D.list.map(b=>Object.assign({},b,{forming:b.t+F.sec>now}));
  }

  // ── CRE Money Flow events, read from the page's own data and rule outputs ──
  function events(sym){
    const M=MF(); if(!M||!M.FL[sym]) return [];
    const out=[], seen=new Set(), add=e=>{ if(seen.has(e.id)) return; seen.add(e.id); out.push(e); };
    const N=M.N, F=M.FL[sym], LD=M.LMI.T[sym];
    if(LD){ for(let i=Math.max(0,N-LD.d.length);i<N;i++){ const k=M.stateOf(sym,i); if(!KIND[k]||KIND[k].g!=='L') continue;
      if(i>0&&M.stateOf(sym,i-1)===k) continue;           // the page marks a state on the day it begins
      let n=1; while(i+n<N&&M.stateOf(sym,i+n)===k) n++;
      add({id:'L'+i,kind:k,i,run:n,verdict:LD.d[i-(N-LD.d.length)][4]}); } }
    const S=M.SIG[sym], fo=F.from||0;                     // the page shows GREEN/RED only from F.from (not on reconstructed days)
    for(let i=fo;i<N;i++){ if(S[i]===1) add({id:'G'+i,kind:'FLG',i}); else if(S[i]===-1) add({id:'R'+i,kind:'FLR',i}); }
    M.whaleMarks(sym).forEach(([i,net,ratio])=>add({id:'W'+i,kind:net>0?'WB':'WS',i,net,ratio}));
    out.forEach(e=>e.close=Math.round((M.D0+(e.i+1)*864e5)/1000));   // UTC close of day i (24:00)
    return out.sort((a,b)=>a.i-b.i||a.id.localeCompare(b.id));
  }

  // ── chart ──
  function makeChart(){
    theme=colors();
    const LW=window.LightweightCharts;
    chart=LW.createChart($('fc-c'),{autoSize:true,
      layout:{background:{type:'solid',color:theme.panel},textColor:theme.muted,fontFamily:getComputedStyle(box).getPropertyValue('--mono')||'monospace',fontSize:11},
      grid:{vertLines:{color:theme.line},horzLines:{color:theme.line}},
      rightPriceScale:{borderColor:theme.line,scaleMargins:{top:.1,bottom:.26}},
      timeScale:{borderColor:theme.line,rightOffset:4,timeVisible:false,secondsVisible:false},
      crosshair:{mode:0},
      localization:{locale:EN?'en-US':'vi-VN',priceFormatter:fmtP,timeFormatter:t=>tLabel(t)+' UTC'}});
    cs=chart.addCandlestickSeries({upColor:theme.green,downColor:theme.red,borderUpColor:theme.green,borderDownColor:theme.red,wickUpColor:theme.green,wickDownColor:theme.red,
      priceFormat:{type:'custom',formatter:fmtP,minMove:1e-12}});
    vs=chart.addHistogramSeries({priceScaleId:'vol',priceFormat:{type:'volume'},lastValueVisible:false,priceLineVisible:false});
    chart.priceScale('vol').applyOptions({scaleMargins:{top:.8,bottom:0}});
    chart.subscribeCrosshairMove(p=>ohlcLine(p&&p.time!=null?p.time:null));
    chart.subscribeClick(p=>{ if(!p||p.time==null) return; const k=+p.time; if(groups.has(k)) openDet(k,p.hoveredObjectId); });
    chart.timeScale().subscribeVisibleLogicalRangeChange(r=>{ if(r&&r.from<8) loadMore(); });
    new MutationObserver(()=>{ theme=colors(); restyle(); }).observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});
  }
  function restyle(){
    if(!chart) return;
    chart.applyOptions({layout:{background:{type:'solid',color:theme.panel},textColor:theme.muted},grid:{vertLines:{color:theme.line},horzLines:{color:theme.line}},rightPriceScale:{borderColor:theme.line},timeScale:{borderColor:theme.line}});
    cs.applyOptions({upColor:theme.green,downColor:theme.red,borderUpColor:theme.green,borderDownColor:theme.red,wickUpColor:theme.green,wickDownColor:theme.red});
    if(bars.length) draw(false);
  }

  function ohlcLine(t){
    const b=t!=null?byT.get(+t):bars[bars.length-1];
    if(!b){ $('fc-ohlc').innerHTML=''; return; }
    const ch=(b.c/b.o-1)*100, g=groups.get(b.t);
    $('fc-ohlc').innerHTML=`<b>${esc(tLabel(b.t))} UTC</b>${b.forming?` · <span style="color:var(--amber)">${TT('nến đang chạy','candle in progress')}</span>`:''} · O <b>${fmtP(b.o)}</b> H <b>${fmtP(b.h)}</b> L <b>${fmtP(b.l)}</b> C <b class="${ch>=0?'up':'dn'}">${fmtP(b.c)}</b> <span class="${ch>=0?'up':'dn'}">${(ch>=0?'+':'−')+Math.abs(ch).toFixed(2)}%</span> · Vol <b>${fmtV(b.v)}</b>`
      +(g?` · CRE ${g.length}`:'');
  }

  function draw(fit){
    const F=TF[tf], vis=evs.filter(e=>show[KIND[e.kind].g]);
    cs.setData(bars.map(b=>({time:b.t,open:b.o,high:b.h,low:b.l,close:b.c})));
    vs.setData(bars.map(b=>({time:b.t,value:b.v,color:alpha(b.c>=b.o?theme.green:theme.red,.38)})));
    byT=new Map(bars.map(b=>[b.t,b])); groups=new Map(); place=new Map();
    const first=bars.length?bars[0].t:Infinity, last=bars.length?bars[bars.length-1].t:-Infinity;
    evs.forEach(e=>{ const x=e.close-1, k=candleAt(x);   // the candle that contains the close instant
      const st=k!=null?'on':x<first?'early':x>=last+F.sec?'late':'gap'; place.set(e.id,{k,st});
      if(st==='on'){ if(!groups.has(k)) groups.set(k,[]); groups.get(k).push(e); } });
    const mk=[];
    [...groups.keys()].sort((a,b)=>a-b).forEach(k=>{ const per={};
      groups.get(k).filter(e=>show[KIND[e.kind].g]).forEach(e=>(per[e.kind]=per[e.kind]||[]).push(e));
      Object.keys(per).forEach(kind=>{ const K=KIND[kind], n=per[kind].length;
        mk.push({time:k,position:K.pos,shape:K.shape,color:kcol(kind),text:(K.mt!=null?K.mt:K.txt)+(n>1?'×'+n:''),id:k+'|'+kind,size:1}); }); });
    cs.setMarkers(mk);
    chart.applyOptions({timeScale:{timeVisible:F.sec<86400}});
    if(fit){ const n=bars.length, w=box.clientWidth<520?60:120; chart.timeScale().setVisibleLogicalRange({from:Math.max(-2,n-w),to:n+3}); }
    ohlcLine(null); legend(vis); notes(); list(); live();
    if(detKey!=null&&groups.has(detKey)) openDet(detKey); else if(detKey!=null) closeDet();
  }

  function legend(vis){
    const cnt={}; evs.forEach(e=>{ const p=place.get(e.id); if(p&&p.st==='on') cnt[e.kind]=(cnt[e.kind]||0)+1; });
    const sw=k=>{ const K=KIND[k]; const nm=K.name, c=kcol(k), ic=K.shape==='arrowUp'?`<b style="color:${c}">▲</b>`:K.shape==='arrowDown'?`<b style="color:${c}">▼</b>`:`<i class="${K.shape==='circle'?'c':''}" style="background:${c}"></i>`;
    return `<span class="k">${ic}${esc(K.txt)}${nm!==K.txt?' '+esc(nm):''} <b>${cnt[k]||0}</b></span>`; };
    $('fc-lg').innerHTML=GROUPS.map(([g,lab])=>`<label><input type="checkbox" data-g="${g}" ${show[g]?'checked':''}> <b>${esc(lab)}</b></label>`+Object.keys(KIND).filter(k=>KIND[k].g===g).map(sw).join('')).join('<span style="width:10px"></span>');
  }
  function notes(){
    const D=cache[tok]&&cache[tok][tfKey(tf)];
    $('fc-note').innerHTML=D&&D.at?`<p>GeckoTerminal · ${p2(new Date(D.at).getUTCHours())}:${p2(new Date(D.at).getUTCMinutes())} UTC</p>`:'';
  }
  function list(){
    const M=MF(), L=$('fc-list'), sum=L.querySelector('summary'), ul=L.querySelector('ul');
    const lab={none:TT('chưa có nến','no candles'),on:'',early:TT('trước dữ liệu nến','before candle data'),gap:TT('không có nến','no candle'),late:TT('sau nến cuối','after last candle')};
    sum.textContent=TT(`Tất cả mục CRE của ${tok}: ${evs.length}`,`All CRE items for ${tok}: ${evs.length}`);
    ul.innerHTML=evs.slice().reverse().map(e=>{ const p=place.get(e.id)||{st:'none'}, K=KIND[e.kind];
      return `<li><button type="button" data-e="${e.id}"><span class="d">${dayStr(M,e.i)}</span><i style="width:9px;height:9px;border-radius:2px;background:${kcol(e.kind)};flex:none"></i><span>${esc(K.name)}${e.run>1?` · ${e.run} ${TT('ngày','days')}`:''}</span></button><span class="s ${p.st==='on'?'':'no'}">${p.st==='on'?esc(tLabel(p.k)):esc(lab[p.st]||'')}</span></li>`; }).join('')||`<li>${TT('Không có mục nào.','No items.')}</li>`;
  }

  // ── detail panel: the original record, as stored on the page ──
  function facts(M,sym,i){
    const F=M.FL[sym], P=M.PX[sym][i], r=F.r[i], LD=M.LMI.T[sym], rows=[];
    rows.push([TT('Thời điểm','Timestamp'),dayStr(M,i)+' 24:00 UTC']);
    if(P) rows.push(['Close',fmtP(P[0])+(P[1]!=null?' · MFI '+P[1]:'')]);
    if(r){ const net=r[0]-r[1];
      rows.push([TT('Lệnh lớn','Large trades'),`${TT('mua','buy')} ${usdk0(r[0])} · ${TT('bán','sell')} ${usdk0(r[1])} · ${TT('ròng','net')} <span class="${net<0?'neg':'pos'}">${usdk(net)}</span>`]);
      rows.push([TT('Cá voi','Whales'),`${TT('mua','buy')} ${usdk0(r[2])} · ${TT('bán','sell')} ${usdk0(r[3])} · ${TT('ròng','net')} <span class="${r[2]-r[3]<0?'neg':'pos'}">${usdk(r[2]-r[3])}</span>`]); }
    else rows.push([TT('Lệnh lớn','Large trades'),'—']);
    const k=LD?M.stateOf(sym,i):null; if(k) rows.push(['LMI 2.0',esc(VN[k==='DISU'?'DIS':k]||k)]);
    const fo=F.from||0, s=M.SIG[sym][i]; rows.push(['FL-001',i<fo?'—':s===1?TT('XANH','GREEN'):s===-1?TT('ĐỎ','RED'):TT('trung tính','neutral')]);
    if(i<fo) rows.push([TT('Dữ liệu','Data'),TT('dựng lại','reconstructed')]);
    if(F.partial&&F.partial.includes(i)) rows.push([TT('Dữ liệu','Data'),TT('thiếu một phần','partial')]);
    if(LD&&i===M.N-1&&LD.m){ const m=LD.m;
      rows.push(['LMI '+TT('3 phiên','3 sessions'),`${TT('ròng','net')} ${usdk(m.net)} / ${usdk0(m.gross)} · ${m.n} ${TT('lệnh','trades')} · ${TT('ví mua/bán','buyers/sellers')} ${m.buyers}/${m.sellers} · top-3 ${pp(m.top3)}`]); }
    return `<dl>${rows.map(([a,b])=>`<dt>${a}</dt><dd>${b}</dd>`).join('')}</dl>`;
  }
  function evHead(e){
    const K=KIND[e.kind];
    const x=K.g==='L'?`${TT('Kết luận','Verdict')}: <b>${esc(e.verdict)}</b>${e.run>1?' · '+e.run+TT(' ngày',' days'):''}`
      :K.g==='W'?`${TT('Ròng','Net')} <b class="${e.net<0?'neg':'pos'}">${usdk(e.net)}</b> · ×${e.ratio.toFixed(1)}`:'';
    return `<div class="h"><span class="tag" style="background:${kcol(e.kind)}">${esc(K.txt)}</span>${K.name!==K.txt?`<b>${esc(K.name)}</b>`:''}<span class="cl">${esc(K.cls)}</span>${x?`<span class="cl">· ${x}</span>`:''}</div>`;
  }
  function openDet(k,hid){
    const M=MF(), g=(groups.get(k)||[]).slice(); if(!g.length) return;
    detKey=k; const focus=hid?String(hid).split('|')[1]:null;
    const days=[...new Set(g.map(e=>e.i))].sort((a,b)=>a-b), b=byT.get(k);
    let h=`<button type="button" class="x" data-close>×</button><h4>${esc(tok)} · ${TT('nến','candle')} ${esc(tLabel(k))} UTC${b?` · C ${fmtP(b.c)}`:''}</h4>`;
    days.forEach(i=>{ const es=g.filter(e=>e.i===i);
      h+=`<div class="fc-ev ${focus&&es.some(e=>e.kind===focus)?'hi':''}">${es.map(evHead).join('<div style="height:6px"></div>')}${facts(M,tok,i)}</div>`; });
    const d=$('fc-det'); d.innerHTML=h; d.hidden=false;
  }
  function closeDet(){ detKey=null; const d=$('fc-det'); d.hidden=true; d.innerHTML=''; }

  // ── LIVE: listens to the existing live-price panel ──
  function live(){
    const el=$('fc-live'), L=window.RO_LIVE, a=ADDR[tok], r=L&&a&&L.prices[a];
    const set=(c,b,v)=>{ el.className='fc-live '+c; el.querySelector('.bd').textContent=b; el.querySelector('.v').textContent=v; };
    if(liveLine&&cs){ cs.removePriceLine(liveLine); liveLine=null; }
    if(!a){ set('wait','LIVE',TT('không có contract','no contract')); return; }
    if(!L){ set('wait','LIVE',TT('đang chờ bảng giá live…','waiting for the live panel…')); return; }
    if(!r||r.p==null){ set(L.lastErr?'err':'wait',L.lastErr?TT('LỖI','ERROR'):'LIVE',L.lastErr?TT('chưa có giá: ','no price: ')+L.lastErr:TT('chưa có giá','no price yet')); return; }
    const fresh=Date.now()-r.at<=L.stale, tm=new Date(r.at), ts=p2(tm.getUTCHours())+':'+p2(tm.getUTCMinutes())+':'+p2(tm.getUTCSeconds())+' UTC';
    set(fresh?'live':'old',fresh?'LIVE':TT('CŨ','STALE'),'$'+fmtP(r.p)+' · '+ts+(fresh?'':TT(' · lần cập nhật cuối',' · last update'))+(L.lastErr&&L.lastErrAt>L.lastOk?' · '+L.lastErr:''));
        if(cs&&bars.length) liveLine=cs.createPriceLine({price:r.p,color:fresh?theme.blue:theme.dim,lineWidth:1,lineStyle:2,axisLabelVisible:true,title:fresh?'LIVE':TT('CŨ','STALE')});
  }
  window.addEventListener('ro-live',()=>{ if(booted) live(); });

  // ── loading ──
  async function load(retry){
    const my=++seq, sym=tok, f=tf, src=tfKey(f); closeDet(); if(retry) fail.tried=my;
    $('fc-h').textContent=sym+' · '+TT('biểu đồ nến','candlestick chart');
    if(!ADDR[sym]){ bars=[]; evs=events(sym); place=new Map(); groups=new Map(); cs.setData([]); vs.setData([]); cs.setMarkers([]); $('fc-pool').textContent='';
      msg(esc(TT(`${sym}: không có contract, không có biểu đồ nến.`,`${sym}: no contract, no candlestick chart.`)));
      $('fc-lg').innerHTML=''; $('fc-note').innerHTML=''; $('fc-ohlc').innerHTML=''; list(); live(); return; }
    const C=cache[sym]||(cache[sym]={});
    msg(esc(TT('Đang tải pool và nến…','Loading pool and candles…')));
    try{ if(!C.pool){ const k='ro-fc-pool:'+ADDR[sym]; try{ const v=JSON.parse(sessionStorage.getItem(k)||'null'); if(v&&Date.now()-v.at<36e5) C.pool=v.pool; }catch(e){}
        if(!C.pool){ C.poolP=C.poolP||pickPool(sym,()=>my===seq); C.pool=await C.poolP;   // one request even if loads overlap
          try{ sessionStorage.setItem(k,JSON.stringify({at:Date.now(),pool:C.pool})); }catch(e){} } } }   // pool choice kept 1 h this tab
    catch(e){ delete C.poolP; if(my===seq) (e.message==='superseded'?load():fail(e)); return; }
    if(my!==seq) return;
    const pool=C.pool;
    if(pool.none){ bars=[]; evs=events(sym); place=new Map(); groups=new Map(); list(); cs.setData([]); vs.setData([]); cs.setMarkers([]); $('fc-pool').textContent='';
      msg(esc(TT(`${sym}: không có pool đủ thanh khoản trên GeckoTerminal.`,`${sym}: no liquid pool on GeckoTerminal.`))); return; }
    $('fc-pool').textContent=`${pool.name} · ${pool.dex} · ${TT('thanh khoản','liquidity')} ${fmtV(pool.res)} · vol 24h ${fmtV(pool.vol)} · ${pool.tx} tx`;
    const D=C[src]||(C[src]={list:[],more:true});
    try{ if(!D.list.length){ D.p=D.p||ohlcv(pool.addr,f,0,()=>my===seq); const r=await D.p; if(!D.list.length){ D.list=r.list.sort((a,b)=>a.t-b.t); D.more=r.raw>=1000; D.at=Date.now(); } } }
    catch(e){ delete D.p; if(my===seq) (e.message==='superseded'?load():fail(e)); return; }
    if(my!==seq) return;
    if(!D.list.length){ msg(esc(TT('GeckoTerminal không trả nến nào cho pool này.','GeckoTerminal returned no candles for this pool.'))); return; }
    msg('',false);
    bars=build(D,f); evs=events(sym); draw(true);
  }
  async function loadMore(){
    const C=cache[tok], src=tfKey(tf), D=C&&C[src]; if(!D||!D.more||D.loading||!C.pool||!D.list.length) return;
    D.loading=true; const my=seq, f=tf;
    try{ const r=await ohlcv(C.pool.addr,f,D.list[0].t,()=>my===seq&&f===tf); D.list=merge(r.list,D.list); D.more=r.raw>=1000; }
    catch(e){ D.loading=false; if(e.message==='superseded') return; $('fc-note').insertAdjacentHTML('afterbegin',`<p style="color:var(--red)">${esc(TT('Không tải thêm được lịch sử: ','Could not load more history: ')+e.message)}</p>`); return; }
    D.loading=false; if(my!==seq||f!==tf) return;
    const vr=chart.timeScale().getVisibleRange(); bars=build(D,tf); draw(false); if(vr) chart.timeScale().setVisibleRange(vr);
  }
  // a failed load shows no candles for the chosen view (never the previous view's candles under a new label);
  // one automatic retry after 20 s, since the usual cause is GeckoTerminal's free-tier rate limit
  function fail(e){
    const my=seq, auto=!fail.tried||fail.tried!==my; fail.tried=my;
    bars=[]; evs=events(tok); place=new Map(); groups=new Map(); cs.setData([]); vs.setData([]); cs.setMarkers([]); if(liveLine){ cs.removePriceLine(liveLine); liveLine=null; }
    $('fc-ohlc').innerHTML=''; $('fc-lg').innerHTML=''; $('fc-note').innerHTML=''; closeDet(); list();
    msg(`<div>${esc(TT('Không tải được dữ liệu nến: ','Could not load candles: ')+e.message)}${auto?'<br>'+esc(TT('Tự thử lại sau 20 giây.','Retrying automatically in 20 s.')):''}<br><button type="button" data-retry>${TT('Thử lại','Retry')}</button></div>`);
    if(auto) setTimeout(()=>{ if(my===seq) load(true); },20000);
  }

  function current(){ const b=document.querySelector('#mf-tok [aria-pressed="true"]'); return b?b.dataset.t:null; }
  function sync(){ const t=current(); if(t&&t!==tok){ tok=t; load(); } }

  function boot(){
    if(booted) return; booted=true;
    if(!window.LightweightCharts||!MF()){ msg(esc(TT('Không tải được thư viện biểu đồ hoặc dữ liệu Money Flow; phần Money Flow bên dưới vẫn dùng được.','The chart library or the Money Flow data did not load; the Money Flow section below still works.'))); return; }
    makeChart(); tok=current()||MF().ORDER[0]; load();
    const tb=$('mf-tok'); if(tb){ tb.addEventListener('click',()=>setTimeout(sync,0)); new MutationObserver(sync).observe(tb,{subtree:true,attributes:true,attributeFilter:['aria-pressed']}); }
    $('fc-tf').addEventListener('click',e=>{ const b=e.target.closest('[data-f]'); if(!b||b.dataset.f===tf) return; tf=b.dataset.f;
      $('fc-tf').querySelectorAll('button').forEach(x=>x.setAttribute('aria-pressed',x===b)); load(); });
    box.addEventListener('change',e=>{ const c=e.target.closest('[data-g]'); if(!c) return; show[c.dataset.g]=c.checked; draw(false); });
    box.addEventListener('click',e=>{
      if(e.target.closest('[data-retry]')) load();
      if(e.target.closest('[data-close]')) closeDet();
      const li=e.target.closest('[data-e]'); if(li){ const p=place.get(li.dataset.e)||{st:'none'};
        if(p.st==='on'){ const sec=TF[tf].sec; chart.timeScale().setVisibleRange({from:p.k-40*sec,to:p.k+40*sec}); openDet(p.k); $('ro-fc').scrollIntoView({block:'start',behavior:'smooth'}); }
        else { const e2=evs.find(x=>x.id===li.dataset.e); detKey=null; const M=MF(), d=$('fc-det');
          d.innerHTML=`<button type="button" class="x" data-close>×</button><h4>${esc(tok)} · ${dayStr(M,e2.i)}</h4><div class="cl" style="font-size:12px;color:var(--amber)">${esc(TT('Không có nến','No candle'))}</div><div class="fc-ev">${evHead(e2)}${facts(M,tok,e2.i)}</div>`; d.hidden=false; } } });
  }
  // start only when the Money Flow page is on screen: no API calls from other pages
  const lib=document.getElementById('ro-fc-lib');
  const start=()=>{ if(window.LightweightCharts) boot(); else if(lib){ lib.addEventListener('load',boot,{once:true}); lib.addEventListener('error',boot,{once:true}); } else boot(); };
  if('IntersectionObserver' in window){ const io=new IntersectionObserver(es=>{ if(es.some(x=>x.isIntersecting)){ io.disconnect(); start(); } }); io.observe(box); }
  else start();
})();
</script>
'''


def inject(s):
    # remove the previous run's blocks (each pattern = block + the newline it was inserted with)
    # a re-run puts each block back where it was (byte-stable): blocks become placeholders, then are refilled
    s = re.sub(r'<style id="ro-fc-css">[\s\S]*?</style>\n', '\x00FC_CSS\x00', s)
    s = re.sub(r'<div id="ro-fc" [\s\S]*?</details>\n<div class="fc-det" id="fc-det" hidden aria-live="polite"></div>\n</div>\n', '', s)
    s = re.sub(r'<script id="ro-fc-lib"[^>]*></script>\n<script id="ro-fc-js">[\s\S]*?</script>\n', '\x00FC_JS\x00', s)
    s = s.replace(EXPORT, '')
    if s.count(EXPORT_ANCHOR) != 1:
        sys.exit('ro_flow_chart: Money Flow anchor (window.MFSIG …) not found once — page script changed')
    for need in ('function stOf(i)', 'function marks(f,i0)', 'let tok=', ',rng=', 'const LMI=', 'const FL=', 'const PX='):
        if need not in s:
            sys.exit('ro_flow_chart: Money Flow script changed — missing ' + need)
    if s.count(ANCHOR) != 1:
        sys.exit('ro_flow_chart: anchor ' + ANCHOR + ' not found once — page layout changed')
    s = s.replace(EXPORT_ANCHOR, EXPORT_ANCHOR + EXPORT, 1)
    s = s.replace(ANCHOR, HTML + ANCHOR, 1)
    if '\x00FC_CSS\x00' not in s:
        s = s.replace('</head>', '\x00FC_CSS\x00</head>', 1)
    s = s.replace('\x00FC_CSS\x00', CSS, 1)
    toks, _ = ro_live_price.tokens(s)
    addr = {sym: a for sym, a in toks}
    lib = '<script id="ro-fc-lib" async src="%s" integrity="%s" crossorigin="anonymous"></script>\n' % (LW_URL, LW_SRI)
    js = JS.replace('__ADDR__', json.dumps(addr))
    if '\x00FC_JS\x00' not in s:
        i = s.rindex('</body>')
        s = s[:i] + '\x00FC_JS\x00' + s[i:]
    s = s.replace('\x00FC_JS\x00', lib + js, 1)
    return s


if __name__ == '__main__':
    P.write_text(inject(P.read_text(encoding='utf-8')), encoding='utf-8')
    print('ro-signals.html Money Flow candlestick chart injected')
