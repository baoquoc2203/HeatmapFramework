// Robinhood Signal data feed — builds data.json for the Telegram Mini App and the notifier.
//
//   node tools/ro_data.js                         (GitHub Actions / any machine with Node)
//   osascript -l JavaScript tools/ro_data.js      (stock macOS, no install)
//
//   optional:  --in <page.html>   (default: ro-signals.html at the repo root)
//              --out <file.json>  (default: data.json at the repo root; "-" prints to stdout)
//
// Same method as tools/ro_extract.js: ro-signals.html stays the single source of truth. Its inline
// scripts (not the CRE skin / i18n layers) run against an inert DOM stub so every constant is evaluated
// exactly as the page evaluates it, and this file only SELECTS fields from the result. Nothing about a
// signal is decided here: groups, actions, triggers, levels, odds and flow flags all come from the page.
// The output carries no timestamp of its own, so regenerating unchanged data gives a byte-identical file.

const IS_NODE = typeof require === 'function' && typeof process !== 'undefined';
let ARGS, ROOT, read, write, log;
if (IS_NODE) {
  const fs = require('fs'), path = require('path');
  ARGS = process.argv.slice(2);
  ROOT = path.resolve(__dirname, '..');
  const abs = p => path.isAbsolute(p) ? p : path.resolve(process.cwd(), p);
  read = p => fs.readFileSync(abs(p), 'utf8');
  write = (p, s) => p === '-' ? process.stdout.write(s) : fs.writeFileSync(abs(p), s, 'utf8');
  log = m => process.stderr.write(m + '\n');
} else {
  ObjC.import('Foundation');
  const a = $.NSProcessInfo.processInfo.arguments.js.map(x => x.js);
  const me = a.find(x => /ro_data\.js$/.test(x)) || 'tools/ro_data.js';
  const cwd = $.NSFileManager.defaultManager.currentDirectoryPath.js;
  ROOT = (me.startsWith('/') ? me : cwd + '/' + me).replace(/\/tools\/ro_data\.js$/, '');
  ARGS = a.slice(a.indexOf(me) + 1);
  const abs = p => p.startsWith('/') ? p : cwd + '/' + p;
  read = p => {
    const s = $.NSString.stringWithContentsOfFileEncodingError(abs(p), $.NSUTF8StringEncoding, null);
    if (!s || s.isNil && s.isNil()) throw new Error('cannot read ' + p);
    return s.js;
  };
  write = (p, s) => p === '-' ? console.log(s) : $(s).writeToFileAtomicallyEncodingError(abs(p), true, $.NSUTF8StringEncoding, null);
  log = m => console.log(m);
}
const arg = (k, d) => { const i = ARGS.indexOf(k); return i >= 0 && ARGS[i + 1] ? ARGS[i + 1] : d; };
const IN = arg('--in', ROOT + '/ro-signals.html');
const OUT = arg('--out', ROOT + '/data.json');

// every property is another callable stub, so render code runs and does nothing (as in ro_extract.js)
const stub = () => new Proxy(function () {}, {
  get: (t, k) => k === Symbol.toPrimitive ? () => '' : k === 'length' ? 0
             : k === Symbol.iterator ? function* () {} : stub(),
  set: () => true, apply: () => stub(), construct: () => stub()
});
function evalPage(html, exportExpr) {
  const src = [...html.matchAll(/<script(?![^>]*\bsrc=)(?![^>]*type="application\/)(?![^>]*id="cre-(?:skin|i18n))[^>]*>([\s\S]*?)<\/script>/g)]
    .map(m => m[1]).join('\n;\n');
  const g = {
    document: stub(), localStorage: { getItem: () => null, setItem() {} },
    matchMedia: () => ({ matches: false, addEventListener() {}, addListener() {} }),
    requestAnimationFrame: () => 0, setTimeout: () => 0, clearTimeout() {}, setInterval: () => 0,
    ResizeObserver: function () { return { observe() {}, disconnect() {} }; },
    MutationObserver: function () { return { observe() {} }; },
    IntersectionObserver: function () { return { observe() {} }; },
    getComputedStyle: () => stub(), navigator: stub(), location: stub(), addEventListener() {},
    THREE: stub(), devicePixelRatio: 1, innerWidth: 1280, innerHeight: 800,
    performance: { now: () => 0 }, console: { log() {}, warn() {}, error() {} }
  };
  g.window = g;
  const names = Object.keys(g);
  const out = new Function(...names, src + '\n;return (' + exportExpr + ');')(...names.map(k => g[k]));
  return { out, win: g };
}
// a literal the page declares on one line, e.g. `const PX={...};` — evaluated, not parsed by hand
function literal(html, name) {
  const m = html.match(new RegExp('\\bconst ' + name + '=(\\{.*?\\}|\\[.*?\\]);?\\s*$', 'm'));
  if (!m) return null;
  return new Function('return (' + m[1] + ');')();
}
const strip = h => String(h).replace(/<br\s*\/?>/g, '\n').replace(/<[^>]+>/g, '').replace(/&lt;/g, '<').replace(/&gt;/g, '>')
  .replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, '&').replace(/[ \t]+/g, ' ').trim();
const r2 = v => v == null || !isFinite(v) ? null : Math.round(v * 100) / 100;

const html = read(IN);
// required core; the flow block (LMI / PX) is optional so older page versions still give a diff baseline
for (const need of ['const SIG=[', 'const BTCV=', 'const LEAD=', 'id="brk"']) {
  if (!html.includes(need)) throw new Error('ro-signals.html layout changed — missing ' + need + '; update tools/ro_data.js');
}

// expose the money-flow block's own computed series (daily XANH/ĐỎ flags, whale markers) to this script;
// the block keeps them in local scope, so a hook is added next to where it already publishes MFSIG
const HOOK = 'window.MFSIG={};';
const pageSrc = html.includes(HOOK) ? html.replace(HOOK, 'window.__MFX={SIG,marks:(f,i0,r)=>{const o=rng;rng=r;try{return marks(f,i0)}finally{rng=o}}};' + HOOK) : html;
const { out: page, win } = evalPage(pageSrc, `({
  DATE, LEAD, FOOT, LOT, AVOID, LOGO, G, SHORT, ACT, BTCV, ENG, SKEY, EK,
  ORDER: ORDER.map(s => s.id), SIG
})`);

// money-flow block (its own IIFE): the flags the page itself publishes, plus its declared data literals
const MFSIG = win.MFSIG || {};
const LMI = literal(html, 'LMI') || { T: {} };
const PX = literal(html, 'PX') || {};
const FL = literal(html, 'FL') || {};                             // per token: th, W, r[day] = [large buy, large sell, whale buy, whale sell] ($k)
const VN = literal(html, 'VN') || {};
const mo = html.match(/\bconst ORDER=(\[[^\]]*\]),D0=/);          // the flow block's ORDER (the radar has its own)
const MF_ORDER = mo ? JSON.parse(mo[1]) : Object.keys(PX);
const d0m = html.match(/D0=Date\.UTC\((\d+),(\d+),(\d+)\)/);
const D0 = d0m ? Date.UTC(+d0m[1], +d0m[2], +d0m[3]) : null;
const dayLabel = i => { if (D0 == null) return null; const d = new Date(D0 + i * 864e5);
  return String(d.getUTCDate()).padStart(2, '0') + '/' + String(d.getUTCMonth() + 1).padStart(2, '0'); };
const BTC_LAB = ['Ủng hộ', 'Trung lập', 'Rủi ro', 'Báo động'];   // renderBTC() labels, index = BTCV.level

const [dd, mm, yyyy] = page.DATE.split('/');
const groups = Object.fromEntries(Object.entries(page.G).map(([k, v]) => [k, v.t]));

const signals = page.SIG.map(s => {
  const c = (s.det || []).find(x => /contract/i.test(x[0]));
  const flowKey = String(s.t).toUpperCase();
  const lm = LMI.T && LMI.T[flowKey];
  const e = s.e;
  const logoKey = page.SKEY(s.id);
  let actText = null;
  try { actText = page.ACT[s.act] ? page.ACT[s.act](s) : null; } catch (err) { actText = null; }
  return {
    id: s.id, ticker: s.t, sub: s.sub || null,
    group: s.g, group_label: groups[s.g] || s.g,
    action: s.act, action_label: page.SHORT[s.act] || s.act, action_text: actText,
    now: !!s.now, waiting: s.below ? (s.wait || true) : null, event_only: !!s.ev,
    price: s.px, change_pct: s.ch, trigger: s.trig ?? null, dist_pct: r2(s.dist),
    levels: s.lv || null,
    status_text: s.st || null,
    details: (s.det || []).filter(x => !/contract/i.test(x[0])),
    contract: c ? ((c[1].match(/0x[0-9a-fA-F]{40}/) || [null])[0]) : null,
    odds: e ? {
      verdict: e.v.k, verdict_label: e.v.t, watch: !!e.watch,
      be: e.be ?? null, t0: e.t0 ?? null, tp: e.tp ?? null, t5: e.t5 ?? null, kill: e.kill ?? null, add: e.add ?? null,
      days_to_tp: e.dT ?? null, cls: e.C ? e.C.t : null, reliability: e.rel ? e.rel.t : null, note: e.note || null
    } : null,
    liquidity: s.lq ? { label: s.lq.g.t, mcap: s.lq.m, vol: s.lq.v } : null,
    flow: flowKey in MFSIG ? MFSIG[flowKey] : null,
    lmi: lm ? { v: lm.v, label: VN[lm.v] || lm.v, why: lm.why || null } : null,
    logo: page.LOGO[logoKey] || page.LOGO[String(s.t).toLowerCase()] || null
  };
});

// breakout layer is static HTML in the page
const bi = html.indexOf('id="brk"'), bj = html.indexOf('</section>', bi);
const brk = html.slice(bi, bj);
const btab = [...brk.matchAll(/<table>([\s\S]*?)<\/table>/g)].map(t =>
  [...t[1].matchAll(/<tr>([\s\S]*?)<\/tr>/g)].map(r => [...r[1].matchAll(/<t[hd][^>]*>([\s\S]*?)<\/t[hd]>/g)].map(c => c[1])));
const live = btab[0] || [];
const breakout = {
  title: strip((brk.match(/<h2>([\s\S]*?)<\/h2>/) || ['', ''])[1]),
  intro: strip((brk.match(/<div class="mf-hd"><div><h2>[\s\S]*?<\/h2><p>([\s\S]*?)<\/p>/) || ['', ''])[1]),
  asof: strip((brk.match(/<span class="stamp">([\s\S]*?)<\/span>/) || ['', ''])[1]),
  columns: (live[0] || []).map(strip),
  rows: live.slice(1).map(r => {
    const head = r[0] || '';
    const contract = (head.match(/0x[0-9a-fA-F]{40}/) || [null])[0];
    const label = strip(head.replace(/<br[\s\S]*$/, ''));
    const parts = label.split(' · ');
    return { ticker: parts[0] || label, name: parts[1] || null, date: parts[2] || null, flags: parts.slice(3).join(' · ') || null,
             contract, cells: r.slice(1).map(strip) };
  }),
  summary: strip(([...brk.matchAll(/<p[^>]*>([\s\S]*?)<\/p>/g)][1] || ['', ''])[1])
};

const MFX = win.__MFX || null;
// the window a range shows, chosen exactly as the page's draw() chooses it
const flowStart = (p, f, r) => Math.max(p.length - r, f.from || 0, p.findIndex(x => x), f.r.findIndex(x => x));
const flowBasket = MF_ORDER.map(t => {
  const p = PX[t] || [];
  const lm = LMI.T && LMI.T[t];
  const f = FL[t];
  const marks = {};
  if (MFX && f && p.length) for (const r of [30, 90]) marks[r] = MFX.marks(f, flowStart(p, f, r), r).map(m => [m[0], r2(m[1])]);
  const wallets = k => lm && lm[k] ? lm[k] : f && f[k] ? f[k].map(w => [w[0], w[1], w[2], w[3], w[4], w[6], 0]) : [];
  return { ticker: t, flow: t in MFSIG ? MFSIG[t] : null,
           lmi: lm ? { v: lm.v, label: VN[lm.v] || lm.v, why: lm.why || null } : null,
           closes: p.map(x => x && x[0] != null ? x[0] : null), mfi: p.map(x => x && x[1] != null ? x[1] : null),
           // the page's own money-flow series, as declared (additive fields; null = no data that day)
           large_min_usd: f ? f.th ?? null : null, whale_min_usd: f ? f.W ?? null : null,
           money_k: f && Array.isArray(f.r) ? f.r.map(r => Array.isArray(r) ? r.slice(0, 4) : null) : null,
           partial_days: f && Array.isArray(f.partial) ? f.partial : [], from_day: f && f.from != null ? f.from : null,
           // page-computed: daily XANH (1) / ĐỎ (-1) flags, whale markers per range [day, whale net $k]
           flow_days: MFX && MFX.SIG[t] ? MFX.SIG[t].slice() : null, whale_marks: MFX ? marks : null,
           // LMI 2.0 as the page holds it: daily verdicts (aligned to the last day), pillar metrics, wallets
           // wallet row = [wallet, net $k, buy $k, sell $k, avg buy price, days, multi-token flag]
           lmi_days: lm && Array.isArray(lm.d) ? lm.d.map(x => x[4]) : null,
           lmi_metrics: lm && lm.m ? Object.assign({}, lm.m, { mm_wallets: lm.mmN ?? null, mm_share: lm.mmS ?? null, dup_share: lm.dup ?? null }) : null,
           whales_top: wallets('top'), whales_bot: wallets('bot') };
});

const B = page.BTCV;
const data = {
  schema: 'ro-signal-feed/1',
  source: 'ro-signals.html',
  asof: page.DATE,
  asof_iso: `${yyyy}-${mm}-${dd}`,
  lead: page.LEAD,
  disclaimer: page.FOOT,
  lottery_note: page.LOT,
  labels: { groups, actions: page.SHORT, lmi: VN, btc_levels: BTC_LAB, flow: { '1': 'Dòng tiền XANH', '-1': 'Dòng tiền ĐỎ', '0': 'Dòng tiền —' } },
  odds_engine: { asof: page.ENG.asof, window: page.ENG.win },
  order: page.ORDER,
  signals,
  btc: { level: B.level, level_label: BTC_LAB[B.level], price: B.price, levels: B.lv, counts: B.cnt, beta: B.beta,
         closes: B.closes, why: B.why, source: B.src },
  flow: { lmi_asof: LMI.asof || null, days: flowBasket.length ? flowBasket[0].closes.length : 0, first_day: dayLabel(0),
          last_day: dayLabel((flowBasket[0] || { closes: [] }).closes.length - 1), basket: flowBasket },
  breakout,
  scan_log: page.AVOID
};

write(OUT, JSON.stringify(data, null, 1) + '\n');
log(`ro_data: ${signals.length} signals, ${flowBasket.length} flow tokens, ${breakout.rows.length} breakout rows, as of ${page.DATE} -> ${OUT}`);
