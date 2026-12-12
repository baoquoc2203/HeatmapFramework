// Robinhood Radar — read-only history API (Supabase Edge Function, Deno).
//
// Deploy (migration step 6, after the shadow phase):  supabase functions deploy history --no-verify-jwt
// Secret (set in Supabase, never in this repository):  supabase secrets set RADAR_READER_DB_URL=...
//   the radar_reader role's connection string (session pooler). That role can SELECT the api.* views and call
//   ops.take_quota(); it cannot see any table directly and cannot write anything else.
//
// GET /functions/v1/history?view=<view>&...      every answer is JSON, newest data last, keyset-paginated
//   view=snapshots                        [after=YYYY-MM-DD]
//   view=signals   [id=<signal id>]       [after=YYYY-MM-DD&after_id=<signal id>]
//   view=events    [id=<signal id>]       [after=YYYY-MM-DD&after_id=<event key>]
//   view=flow      ticker=<TICKER>        [after=YYYY-MM-DD]
//   view=breakouts                        [after=YYYY-MM-DD&after_id=<position>]
//   limit=1..500 (default 200). The response carries "next" (the cursor parameters for the next page) or null.
// Rate limit: 60 requests per minute per client, counted in ops.api_quota under a salted daily hash of the IP
// (the IP itself is never stored). Over the limit: HTTP 429 with Retry-After.
//
// NOT RUN YET: written for Supabase's Deno runtime; it has not been deployed or executed (no Deno on the build
// machine). Test it with `supabase functions serve history` before deploying.

import postgres from "npm:postgres@3.4.5";

const DB_URL = Deno.env.get("RADAR_READER_DB_URL");
const sql = DB_URL ? postgres(DB_URL, { max: 2, prepare: false, idle_timeout: 20, connect_timeout: 10 }) : null;

const DAY = /^\d{4}-\d{2}-\d{2}$/;
const ID = /^[^\u0000-\u001f\u007f]{1,200}$/; // ids and event keys ("2026-12-09|FLOW|hmm|Dòng tiền —|…"); always bound, never spliced
const TICKER = /^[A-Za-z0-9._-]{1,32}$/;
const MAX_LIMIT = 500;
const PER_MINUTE = 60;

const HEADERS = {
  "content-type": "application/json; charset=utf-8",
  "access-control-allow-origin": "*",
  "access-control-allow-methods": "GET, OPTIONS",
  "access-control-allow-headers": "authorization, apikey, content-type",
  "x-content-type-options": "nosniff",
};

function reply(status: number, body: unknown, cache = "no-store", extra: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), { status, headers: { ...HEADERS, "cache-control": cache, ...extra } });
}

async function bucketFor(req: Request): Promise<string> {
  const ip = (req.headers.get("x-forwarded-for") ?? "").split(",")[0].trim() || "unknown";
  const day = new Date().toISOString().slice(0, 10);
  const data = new TextEncoder().encode(`radar-history|${day}|${ip}`);
  const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", data));
  return Array.from(hash.slice(0, 16), (b) => b.toString(16).padStart(2, "0")).join("");
}

function page(rows: Record<string, unknown>[], limit: number, cursor: (r: Record<string, unknown>) => Record<string, string>) {
  const more = rows.length > limit;
  const data = more ? rows.slice(0, limit) : rows;
  return { data, next: more ? cursor(data[data.length - 1]) : null };
}

const iso = (v: unknown) => (v instanceof Date ? v.toISOString().slice(0, 10) : String(v));

Deno.serve(async (req) => {
  if (req.method === "OPTIONS") return new Response(null, { status: 204, headers: HEADERS });
  if (req.method !== "GET") return reply(405, { error: "GET only" });
  if (!sql) return reply(503, { error: "history API is not configured" });

  const q = new URL(req.url).searchParams;
  const view = q.get("view") ?? "signals";
  const limit = Math.min(Math.max(parseInt(q.get("limit") ?? "200", 10) || 200, 1), MAX_LIMIT);
  const after = q.get("after");
  const afterId = q.get("after_id");
  const id = q.get("id");
  if (after !== null && !DAY.test(after)) return reply(400, { error: "after must be YYYY-MM-DD" });
  if (afterId !== null && (!ID.test(afterId) || after === null)) return reply(400, { error: "after_id needs after" });
  if (id !== null && !ID.test(id)) return reply(400, { error: "id is not valid" });

  try {
    const [{ ok }] = await sql`select ops.take_quota(${await bucketFor(req)}, ${PER_MINUTE}, 60) as ok`;
    if (!ok) return reply(429, { error: `rate limit: ${PER_MINUTE} requests per minute` }, "no-store", { "retry-after": "60" });

    const n = limit + 1;
    const a = after ?? "0001-01-01";
    let out;
    switch (view) {
      case "snapshots": {
        const rows = await sql`select * from api.snapshots where asof_day > ${a}::date
                               order by asof_day, revision limit ${n}`;
        out = page(rows, limit, (r) => ({ after: iso(r.asof_day) }));
        break;
      }
      case "signals": {
        const rows = await sql`select * from api.signal_history
                               where (${id}::text is null or signal_id = ${id})
                                 and (asof_day, signal_id) > (${a}::date, ${afterId ?? ""})
                               order by asof_day, signal_id limit ${n}`;
        out = page(rows, limit, (r) => ({ after: iso(r.asof_day), after_id: String(r.signal_id) }));
        break;
      }
      case "events": {
        const rows = await sql`select * from api.signal_events
                               where (${id}::text is null or signal_id = ${id})
                                 and (asof_day, event_key) > (${a}::date, ${afterId ?? ""})
                               order by asof_day, event_key limit ${n}`;
        out = page(rows, limit, (r) => ({ after: iso(r.asof_day), after_id: String(r.event_key) }));
        break;
      }
      case "flow": {
        const t = q.get("ticker");
        if (!t || !TICKER.test(t)) return reply(400, { error: "flow needs ticker=<TICKER>" });
        const rows = await sql`select * from api.flow_series where ticker = upper(${t}) and trade_day > ${a}::date
                               order by trade_day limit ${n}`;
        out = page(rows, limit, (r) => ({ after: iso(r.trade_day) }));
        break;
      }
      case "breakouts": {
        const pos = afterId === null ? -1 : parseInt(afterId, 10);
        if (Number.isNaN(pos)) return reply(400, { error: "after_id must be a number for breakouts" });
        const rows = await sql`select * from api.breakouts where (asof_day, position) > (${a}::date, ${pos})
                               order by asof_day, position limit ${n}`;
        out = page(rows, limit, (r) => ({ after: iso(r.asof_day), after_id: String(r.position) }));
        break;
      }
      default:
        return reply(400, { error: "view must be snapshots, signals, events, flow or breakouts" });
    }
    // closed days do not change; a short browser cache and a longer CDN cache keep the database quiet
    return reply(200, { view, limit, ...out }, "public, max-age=300, s-maxage=900");
  } catch (e) {
    console.error("history:", e instanceof Error ? e.name : "error"); // no query text, no connection details
    return reply(500, { error: "internal error" });
  }
});
