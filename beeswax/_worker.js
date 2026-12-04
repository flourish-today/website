// Serves the site's visitor analytics (self-hosted Umami) from the site's own address.
// _routes.json sends only /-/ here; everything else is a static file.
const ANALYTICS = "https://forgejo.sungrazing-parrotfish.ts.net";
// sec-ch-ua is the brand Chromium browsers send, so Brave, Edge and Opera aren't all counted as Chrome.
const PASSED_ON = ["content-type", "user-agent", "accept-language", "sec-ch-ua", "x-umami-cache"];
// Big cloud providers, where most bots that run a real browser live, by network number. VPN and Nym
// servers rent from some of them too, so the tag names the company and says nothing about being a bot.
const CLOUD_NETWORKS = new Map([
  [15169, "Google"], [396982, "Google"], [19527, "Google"], [16509, "Amazon"], [14618, "Amazon"],
  [8075, "Microsoft"], [14061, "DigitalOcean"], [24940, "Hetzner"], [213230, "Hetzner"], [16276, "OVH"],
  [63949, "Linode"], [31898, "Oracle"], [20473, "Vultr"], [45102, "Alibaba"], [37963, "Alibaba"],
  [132203, "Tencent"], [12876, "Scaleway"], [51167, "Contabo"],
]);

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (!url.pathname.startsWith("/-/")) return env.ASSETS.fetch(request);
    if (request.method !== "GET" && request.method !== "POST") return new Response(null, { status: 405 });

    // The privacy policy promises no replays or heatmaps for browsers that send Global Privacy Control or
    // Do Not Track: the recorder (uxr.js, its settings under uxc/ and its uploads to uxr) gets nothing.
    const optedOut = request.headers.get("sec-gpc") === "1" || request.headers.get("dnt") === "1";
    if (optedOut && /^\/-\/ux[rc]/.test(url.pathname)) {
      return new Response(null, { status: 204, headers: { "cache-control": "no-store" } });
    }

    const headers = new Headers();
    for (const name of PASSED_ON) {
      const value = request.headers.get(name);
      if (value) headers.set(name, value);
    }
    // Umami would otherwise see Cloudflare's address instead of the visitor's. The key (a secret in the
    // Pages project's settings) tells the server the address comes from here, not from anyone claiming it.
    headers.set("x-visitor-ip", request.headers.get("cf-connecting-ip") ?? "");
    if (env.VISITOR_KEY) headers.set("x-visitor-key", env.VISITOR_KEY);

    // Tags show in Umami's filters; "contains" finds a tag even when a visit has both.
    const tags = [];
    if (optedOut) tags.push("Opted out");
    const cloud = CLOUD_NETWORKS.get(request.cf?.asn);
    if (cloud) tags.push(`Cloud server: ${cloud}`);

    let body = request.method === "POST" ? request.body : null;
    if (tags.length && url.pathname === "/-/ux" && request.method === "POST") body = await tagged(request, tags.join(", "));

    const upstream = await fetch(ANALYTICS + url.pathname + url.search, { method: request.method, headers, body });
    const response = new Headers();
    for (const name of ["content-type", "cache-control"]) {
      const value = upstream.headers.get(name);
      if (value) response.set(name, value);
    }
    return new Response(upstream.body, { status: upstream.status, headers: response });
  },
};

async function tagged(request, tag) {
  const event = await request.json().catch(() => null);
  if (event?.payload) event.payload.tag = tag;
  return JSON.stringify(event);
}
