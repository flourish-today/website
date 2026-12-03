// Serves the site's visitor analytics (self-hosted Umami) from the site's own address.
// _routes.json sends only /-/ here; everything else is a static file.
const ANALYTICS = "https://forgejo.sungrazing-parrotfish.ts.net";
const PASSED_ON = ["content-type", "user-agent", "accept-language", "x-umami-cache"];
// Big cloud providers, where most bots that run a real browser live. Consumer VPNs aren't listed, so
// their users still count as people. By network number: Google, Amazon, Microsoft, DigitalOcean, Hetzner,
// OVH, Linode, Oracle, Vultr, Alibaba, Tencent, Scaleway, Contabo.
const CLOUD_NETWORKS = new Set([
  15169, 396982, 19527, 16509, 14618, 8075, 14061, 24940, 213230, 16276, 63949, 31898, 20473, 45102, 37963,
  132203, 12876, 51167,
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
    // Umami would otherwise see Cloudflare's address instead of the visitor's.
    headers.set("x-visitor-ip", request.headers.get("cf-connecting-ip") ?? "");

    // Tags show in Umami's filters; "contains" finds a tag even when a visit has both.
    const tags = [];
    if (optedOut) tags.push("Opted out");
    if (CLOUD_NETWORKS.has(request.cf?.asn)) tags.push("Cloud server");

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
