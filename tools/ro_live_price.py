#!/usr/bin/env python3
"""Live price panel for ro-signals.html — display only.

    python3 tools/ro_live_price.py        (tools/ro_signals_skin.py also calls inject())

Adds one section (#ro-live), one <style> and one <script> to the page. In the browser the script asks
GeckoTerminal for the current USD price of every tracked token, once on load and then every 2 minutes,
and shows symbol, price and the time the price was fetched.

  * The token list is NOT typed here. It is read from the page's own signal table (const SIG): each
    entry's symbol `t` and its ["Contract","0x…"] row. "Token giả" (fake-token) rows are never read.
    A token with no contract row is left out and named under the table.
  * LIVE prices are display only. Nothing here touches SIG, PX, the flow data, the signal rules or any
    close-based logic: the panel only reads its own list and writes into #ro-live.
  * One request per 30 tokens (GeckoTerminal's simple token_price endpoint takes up to 30 addresses).
  * A price older than STALE_MS, or one from a refresh that failed, is shown greyed and labelled as old;
    a missing price shows as "—". An old price is never shown with the LIVE badge.

Idempotent: running it again replaces the previous panel.
"""
import json, pathlib, re, sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
P = ROOT / 'ro-signals.html'

# GeckoTerminal network id for Robinhood Chain. Not stored anywhere else in the repo; taken from
# GET https://api.geckoterminal.com/api/v2/networks (id "robinhood", name "Robinhood",
# coingecko_asset_platform_id "robinhood"), checked 2026-12-16: every contract in the page's SIG table
# resolved on it, with on-chain symbols matching the page (AMC's contract is "A Meme Coin", symbol MEME).
NETWORK = 'robinhood'
API = 'https://api.geckoterminal.com/api/v2/simple/networks/%s/token_price/' % NETWORK
EVERY_MS = 120_000          # refresh every 2 minutes
STALE_MS = 180_000          # older than this is no longer shown as live (one missed refresh + margin)
CHUNK = 30                  # addresses per request (endpoint limit)


def tokens(s):
    """[(symbol, address)] in page order, one per contract; and symbols that have no contract."""
    a = s.index('const SIG=[')
    b = s.index('\n];', a)
    out, seen, nocontract = [], {}, []
    for line in s[a:b].split('\n'):
        m = re.search(r'\{id:"([^"]+)",g:"[^"]*",t:"([^"]+)"', line)
        if not m:
            continue
        sym = m.group(2)
        cs = re.findall(r'\["Contract",\s*"(0x[0-9a-fA-F]{40})"\]', line)
        if len(cs) > 1:
            sys.exit('ro_live_price: %s has %d contract rows' % (sym, len(cs)))
        if not cs:
            nocontract.append(sym)
            continue
        addr = cs[0].lower()
        if addr in seen:
            if seen[addr] != sym:
                sys.exit('ro_live_price: %s is listed as both %s and %s' % (addr, seen[addr], sym))
            continue
        seen[addr] = sym
        out.append((sym, addr))
    have = set(seen.values())
    missing = sorted({x for x in nocontract if x not in have})
    if not out:
        sys.exit('ro_live_price: no ["Contract", …] rows found in const SIG — page layout changed')
    return out, missing


CSS = r'''<style id="ro-live-css">
/* Live price panel (tools/ro_live_price.py) — display only */
#ro-live .lv-hd{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap}
#ro-live .lv-hd h2{margin:0;font-size:17px;font-weight:800;display:flex;align-items:center;gap:8px}
#ro-live .lv-note{margin:4px 0 0;font-size:12.5px;color:var(--muted);max-width:86ch}
#ro-live .lv-badge{display:inline-flex;align-items:center;gap:6px;border-radius:999px;padding:3px 9px;font:700 11px var(--mono);letter-spacing:.06em}
#ro-live .lv-badge i{width:7px;height:7px;border-radius:50%;background:currentColor}
#ro-live .lv-badge.live{background:var(--gBg,rgba(31,158,110,.14));color:var(--green,#1f9e6e)}
#ro-live .lv-badge.live i{animation:lvp 1.6s ease-in-out infinite}
#ro-live .lv-badge.old{background:var(--aBg,rgba(208,138,18,.14));color:var(--amber,#d08a12)}
#ro-live .lv-badge.err{background:var(--rBg,rgba(224,71,76,.14));color:var(--red,#e0474c)}
#ro-live .lv-badge.wait{background:var(--nBg,rgba(120,130,150,.14));color:var(--muted)}
@keyframes lvp{50%{opacity:.25}}
@media (prefers-reduced-motion:reduce){#ro-live .lv-badge.live i{animation:none}}
#ro-live .lv-st{font:12px var(--mono);color:var(--muted);margin:12px 0 4px;min-height:1.4em}
#ro-live .lv-st.err{color:var(--red,#e0474c)}
#ro-live .lv-wrap{overflow-x:auto}
#ro-live table{width:100%;border-collapse:collapse;font-size:13px;min-width:300px}
#ro-live th{text-align:left;font-weight:600;color:var(--muted);font-size:12px;padding:6px 8px;border-bottom:1px solid var(--line)}
#ro-live td{padding:7px 8px;border-bottom:1px solid var(--line)}
#ro-live td.p,#ro-live th.p,#ro-live td.t,#ro-live th.t{text-align:right;font-family:var(--mono);white-space:nowrap}
#ro-live td.p{font-size:13px}
#ro-live td.t{font-size:12px;color:var(--muted)}
#ro-live tr.old td.p{color:var(--dim)}
#ro-live tr.old td.t,#ro-live tr.none td.t{color:var(--amber,#d08a12)}
#ro-live tr.none td.p{color:var(--dim)}
#ro-live .lv-foot{margin:10px 0 0;font-size:12px;color:var(--muted)}
@media (max-width:560px){#ro-live td,#ro-live th{padding:6px 5px}#ro-live td.t small{display:block}}
</style>
'''

HTML = '''<section class="mf" id="ro-live" aria-labelledby="ro-live-h" data-close="%(date)s">
<div class="lv-hd"><div><h2 id="ro-live-h"><span data-lv="title">Giá LIVE</span> <span class="lv-badge wait" id="ro-live-badge" role="status"><i></i><span>…</span></span></h2>
<p class="lv-note" data-lv="note">Giá trực tiếp từ GeckoTerminal, chỉ để xem. Không dùng cho tín hiệu, luật theo giá đóng cửa hay quyết định giao dịch: mọi tín hiệu trên trang vẫn tính theo close %(date)s UTC.</p></div></div>
<div class="lv-st" id="ro-live-st" aria-live="polite"></div>
<div class="lv-wrap"><table><thead><tr><th data-lv="th1">Token</th><th class="p" data-lv="th2">Giá LIVE (USD)</th><th class="t" data-lv="th3">Cập nhật</th></tr></thead><tbody id="ro-live-rows"></tbody></table></div>
<p class="lv-foot" id="ro-live-foot"></p>
</section>
'''

JS = r'''<script id="ro-live-js">
/* Live price panel (tools/ro_live_price.py). DISPLAY ONLY: reads its own token list, writes only into #ro-live.
   It never reads or changes SIG, PX, flow data, signal rules or any close-based value. */
(function(){
  const box=document.getElementById('ro-live'); if(!box||!window.fetch) return;
  const TOK=%(tok)s, NOCON=%(nocon)s;
  const API=%(api)s, EVERY=%(every)d, STALE=%(stale)d, CHUNK=%(chunk)d, TIMEOUT=15000;
  const EN=(()=>{ try{ const u=new URLSearchParams(location.search).get('lang'); if(u) return u==='en'; return localStorage.getItem('cre-lang')==='en'; }catch(e){ return false; } })();
  const TT=(vi,en)=>EN?en:vi;
  const $=id=>document.getElementById(id), esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const close=box.dataset.close||'';
  if(EN){
    const L={title:'LIVE price',note:'Current prices from GeckoTerminal, for viewing only. Not used for signals, close-based rules or trade decisions: every signal on this page is still computed on the '+close+' UTC close.',th1:'Token',th2:'LIVE price (USD)',th3:'Updated'};
    box.querySelectorAll('[data-lv]').forEach(e=>{ if(L[e.dataset.lv]) e.textContent=L[e.dataset.lv]; });
  }
  const st={};            // address -> {p: number|null, at: ms of the response that reported it}
  let lastOk=0, lastErr=null, lastErrAt=0, busy=false, timer=null;
  const clock=ms=>new Date(ms).toLocaleTimeString(EN?'en-GB':'vi-VN',{hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false});
  const ago=ms=>{ const m=Math.floor((Date.now()-ms)/60000); return m<1?TT('vừa xong','just now'):m<60?TT(m+' phút trước',m+' min ago'):TT(Math.floor(m/60)+' giờ trước',Math.floor(m/60)+' h ago'); };
  const fmt=p=>{ if(p>=1) return '$'+p.toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:4});
    let s=Number(p.toPrecision(4)).toString(); if(/e/i.test(s)) s=p.toFixed(12).replace(/0+$/,''); return '$'+s; };
  function render(){
    const now=Date.now(), live=lastOk&&now-lastOk<=STALE;
    const b=$('ro-live-badge'), bt=b.querySelector('span');
    const kind=!lastOk&&!lastErr?'wait':live?'live':lastErr&&!lastOk?'err':'old';
    b.className='lv-badge '+kind;
    bt.textContent=kind==='wait'?TT('ĐANG TẢI','LOADING'):kind==='live'?'LIVE':kind==='err'?TT('LỖI','ERROR'):TT('CŨ','STALE');
    const s=$('ro-live-st');
    let msg='';
    if(kind==='wait') msg=TT('Đang lấy giá…','Fetching prices…');
    else if(lastErr&&(!lastOk||lastErrAt>lastOk)){
      msg=TT('Không lấy được giá lúc '+clock(lastErrAt)+' ('+lastErr+'). ','Could not fetch prices at '+clock(lastErrAt)+' ('+lastErr+'). ')
        +(lastOk?TT('Giá dưới đây là của lần thành công lúc '+clock(lastOk)+(live?'.':', đã cũ.'),'Prices below are from the last success at '+clock(lastOk)+(live?'.':' and are stale.')):TT('Chưa có giá nào.','No prices yet.'))
        +TT(' Tự thử lại sau 2 phút.',' Retrying in 2 minutes.');
    } else msg=(live?TT('Cập nhật lúc ','Updated at '):TT('Lần cập nhật cuối lúc ','Last updated at '))+clock(lastOk)+' ('+ago(lastOk)+')'
        +(live?TT(' · làm mới mỗi 2 phút',' · refreshes every 2 minutes'):TT(' · quá 3 phút, giá đã cũ',' · older than 3 minutes, prices are stale'));
    s.textContent=msg; s.classList.toggle('err',kind==='err'||(lastErr&&lastErrAt>lastOk));
    $('ro-live-rows').innerHTML=TOK.map(([sym,a])=>{
      const r=st[a];
      if(!r) return `<tr class="none"><td><b>${esc(sym)}</b></td><td class="p">—</td><td class="t">${kind==='wait'?'…':TT('chưa có','none yet')}</td></tr>`;
      if(r.p==null) return `<tr class="none"><td><b>${esc(sym)}</b></td><td class="p">—</td><td class="t">${TT('không có giá','no price')} · ${clock(r.at)}</td></tr>`;
      const old=now-r.at>STALE;
      return `<tr class="${old?'old':''}"><td><b>${esc(sym)}</b></td><td class="p">${fmt(r.p)}</td><td class="t">${clock(r.at)}${old?` <small>${TT('cũ','stale')}</small>`:''}</td></tr>`;
    }).join('');
    $('ro-live-foot').textContent=TT('Nguồn: GeckoTerminal (API công khai, miễn phí), '+TOK.length+' token theo contract trong bảng tín hiệu của trang, mạng Robinhood. Giờ là giờ máy bạn lúc nhận dữ liệu; API có thể trễ khoảng 1 phút.',
      'Source: GeckoTerminal (free public API), '+TOK.length+' tokens by the contracts in this page’s signal table, Robinhood network. Times are your device’s time when the data arrived; the API can lag about a minute.')
      +(NOCON.length?TT(' Không có contract trong cấu hình nên không hiển thị: '+NOCON.join(', ')+'.',' No contract in the page config, so not shown: '+NOCON.join(', ')+'.'):'');
    publish();
  }
  // Read-only snapshot for other panels on this page (the Money Flow chart): they listen for 'ro-live' instead of
  // polling on their own. Copies, so a reader cannot change this panel's state.
  function publish(){
    const prices={}; Object.keys(st).forEach(a=>prices[a]={p:st[a].p,at:st[a].at});
    window.RO_LIVE={prices,lastOk,lastErr,lastErrAt,stale:STALE,every:EVERY,source:'GeckoTerminal simple/token_price'};
    try{ window.dispatchEvent(new CustomEvent('ro-live',{detail:window.RO_LIVE})); }catch(e){}
  }
  async function getChunk(list){
    const ctl=new AbortController(), t=setTimeout(()=>ctl.abort(),TIMEOUT);
    try{
      const r=await fetch(API+list.join(','),{headers:{Accept:'application/json'},cache:'no-store',signal:ctl.signal});
      if(!r.ok) throw new Error('HTTP '+r.status+(r.status===429?TT(' quá nhiều yêu cầu',' rate limited'):''));
      const j=await r.json(), px=j&&j.data&&j.data.attributes&&j.data.attributes.token_prices;
      if(!px||typeof px!=='object') throw new Error(TT('dữ liệu không đúng dạng','unexpected response'));
      const at=Date.now(), low={}; Object.keys(px).forEach(k=>low[k.toLowerCase()]=px[k]);
      list.forEach(a=>{ const v=low[a], n=v==null?NaN:Number(v); st[a]={p:isFinite(n)&&n>0?n:null,at}; });
    }catch(e){ throw new Error(e&&e.name==='AbortError'?TT('hết thời gian chờ','timed out'):(e&&e.message)||TT('lỗi mạng','network error')); }
    finally{ clearTimeout(t); }
  }
  async function refresh(){
    if(busy) return; busy=true; clearTimeout(timer);
    const addrs=TOK.map(x=>x[1]), jobs=[];
    for(let i=0;i<addrs.length;i+=CHUNK) jobs.push(getChunk(addrs.slice(i,i+CHUNK)));
    const res=await Promise.allSettled(jobs), bad=res.filter(r=>r.status==='rejected');
    if(bad.length<res.length) lastOk=Date.now();
    if(bad.length){ lastErr=String(bad[0].reason&&bad[0].reason.message||bad[0].reason); lastErrAt=Date.now(); }
    else lastErr=null;
    busy=false; render(); timer=setTimeout(refresh,EVERY);
  }
  render(); refresh();
  setInterval(render,15000);                         // ages labels and flips to STALE even if no refresh runs
  document.addEventListener('visibilitychange',()=>{ if(!document.hidden){ render(); if(Date.now()-Math.max(lastOk,lastErrAt)>=EVERY) refresh(); } });
})();
</script>
'''


def inject(s):
    # each pattern removes exactly what the last run inserted (block + its newline), so reruns are byte-stable
    s = re.sub(r'<style id="ro-live-css">[\s\S]*?</style>\n', '', s)
    s = re.sub(r'\n<section class="mf" id="ro-live"[\s\S]*?</section>', '', s)
    s = re.sub(r'<script id="ro-live-js">[\s\S]*?</script>\n', '', s)
    toks, missing = tokens(s)
    m = re.search(r'const DATE="(\d\d/\d\d/\d{4})"', s)
    date = m.group(1) if m else ''
    anchor = '<section class="list" id="list"></section>'
    if s.count(anchor) != 1:
        sys.exit('ro_live_price: anchor ' + anchor + ' not found once — page layout changed')
    s = s.replace(anchor, anchor + '\n' + (HTML % {'date': date}).rstrip('\n'), 1)
    s = s.replace('</head>', CSS + '</head>', 1)
    js = JS % {'tok': json.dumps([[a, b] for a, b in toks]), 'nocon': json.dumps(missing),
               'api': json.dumps(API), 'every': EVERY_MS, 'stale': STALE_MS, 'chunk': CHUNK}
    i = s.rindex('</body>')
    s = s[:i] + js + s[i:]
    return s, len(toks), missing


if __name__ == '__main__':
    s, n, missing = inject(P.read_text(encoding='utf-8'))
    P.write_text(s, encoding='utf-8')
    print('ro-signals.html live price panel · %d tokens · no contract: %s' % (n, ', '.join(missing) or 'none'))
