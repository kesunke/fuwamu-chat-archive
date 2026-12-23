// Cloudflare Worker: full-text-ish comment search for the fuwamu-chat-archive
// search page. Queries Turso directly over its HTTP API (same /v2/pipeline
// wire format as scripts/db.py) so the browser never has to download the
// whole messages table.

const PAGE_SIZE = 50;
const MAX_PAGE = 10000;
const KNOWN_KINDS = new Set([
  "チャット",
  "スパチャ",
  "スパチャ(スタンプ)",
  "新規メンバー",
  "ギフト受領",
  "ギフト購入",
]);

const CORS_HEADERS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type",
};

function jsonResponse(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", ...CORS_HEADERS },
  });
}

function endpoint(databaseUrl) {
  const https = databaseUrl.replace(/^libsql:\/\//, "https://").replace(/^turso:\/\//, "https://");
  return https.replace(/\/$/, "") + "/v2/pipeline";
}

function arg(value) {
  if (value === null || value === undefined) return { type: "null" };
  if (typeof value === "number" && Number.isInteger(value)) return { type: "integer", value: String(value) };
  if (typeof value === "number") return { type: "float", value };
  return { type: "text", value: String(value) };
}

async function runPipeline(env, statements) {
  const requests = statements.map(([sql, args]) => ({
    type: "execute",
    stmt: { sql, args: (args || []).map(arg) },
  }));
  requests.push({ type: "close" });

  const resp = await fetch(endpoint(env.TURSO_DATABASE_URL), {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.TURSO_AUTH_TOKEN}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ requests }),
  });

  if (!resp.ok) {
    throw new Error(`Turso HTTP ${resp.status}: ${await resp.text()}`);
  }

  const data = await resp.json();
  const results = [];
  for (const item of data.results || []) {
    if (item.type !== "ok") {
      throw new Error(`Turso request failed: ${JSON.stringify(item)}`);
    }
    if (!item.response || item.response.type !== "execute") continue;
    const { cols, rows } = item.response.result;
    const names = cols.map((c) => c.name);
    results.push(
      rows.map((row) => {
        const obj = {};
        row.forEach((cell, i) => {
          obj[names[i]] = cell.type === "null" ? null : cell.value;
        });
        return obj;
      })
    );
  }
  return results;
}

async function handleSearch(url, env) {
  const q = (url.searchParams.get("q") || "").trim();
  if (!q) return jsonResponse({ total: 0, page: 1, results: [] });

  let kind = url.searchParams.get("kind") || "all";
  if (kind !== "all" && !KNOWN_KINDS.has(kind)) kind = "all";

  const member = url.searchParams.get("member") === "1" ? 1 : 0;

  let page = parseInt(url.searchParams.get("page"), 10);
  if (!Number.isFinite(page) || page < 1) page = 1;
  if (page > MAX_PAGE) page = MAX_PAGE;

  const like = `%${q}%`;
  const whereSql =
    "(m.author_name LIKE ? OR m.text LIKE ?)" +
    " AND (? = 'all' OR m.kind = ?)" +
    " AND (? = 1 OR v.is_member = 0)";
  const whereArgs = [like, like, kind, kind, member];

  const countSql = `SELECT COUNT(*) AS total FROM messages m JOIN videos v ON v.video_id = m.video_id WHERE ${whereSql}`;
  const pageSql =
    `SELECT m.ts AS d, m.author_name AS a, m.text AS msg, m.offset_sec AS o, m.kind AS k, m.parts_json AS p,` +
    ` v.video_id AS video_id, v.title AS video_title, v.is_member AS is_member` +
    ` FROM messages m JOIN videos v ON v.video_id = m.video_id WHERE ${whereSql}` +
    ` ORDER BY m.ts ASC LIMIT ? OFFSET ?`;

  const offset = (page - 1) * PAGE_SIZE;
  const [countRows, pageRows] = await runPipeline(env, [
    [countSql, whereArgs],
    [pageSql, [...whereArgs, PAGE_SIZE, offset]],
  ]);

  const total = countRows[0] ? Number(countRows[0].total) : 0;
  const results = pageRows.map((r) => {
    const out = {
      d: Number(r.d),
      a: r.a,
      m: r.msg,
      o: r.o === null ? null : Number(r.o),
      video_id: r.video_id,
      video_title: r.video_title,
      is_member: Number(r.is_member) === 1, // Turso returns INTEGER cells as strings; "0" is truthy in JS
    };
    if (r.k && r.k !== "チャット") out.k = r.k;
    if (r.p) out.p = JSON.parse(r.p);
    return out;
  });

  return jsonResponse({ total, page, results });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: CORS_HEADERS });
    }
    if (request.method !== "GET") {
      return jsonResponse({ error: "method not allowed" }, 405);
    }
    if (url.pathname !== "/search") {
      return jsonResponse({ error: "not found" }, 404);
    }

    try {
      return await handleSearch(url, env);
    } catch (err) {
      return jsonResponse({ error: String(err && err.message ? err.message : err) }, 500);
    }
  },
};
