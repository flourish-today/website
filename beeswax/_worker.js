// Serves the site's visitor analytics (self-hosted Umami) from the site's own address.
// _routes.json sends only /-/ here; everything else is a static file.
const ANALYTICS = "https://forgejo.sungrazing-parrotfish.ts.net";
const WEBSITE_ID = "3a959d0f-0abb-4981-85f1-0064a8232124";
const PASSED_ON = ["content-type", "user-agent", "accept-language", "x-umami-cache"];
const NOTHING = { status: 204, headers: { "cache-control": "no-store" } };

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    if (!url.pathname.startsWith("/-/")) return env.ASSETS.fetch(request);
    if (request.method !== "GET" && request.method !== "POST") return new Response(null, { status: 405 });
    if (request.headers.get("sec-gpc") === "1" || request.headers.get("dnt") === "1") return optedOut(request, url, ctx);

    const headers = new Headers();
    for (const name of PASSED_ON) {
      const value = request.headers.get(name);
      if (value) headers.set(name, value);
    }
    // Umami would otherwise see Cloudflare's address instead of the visitor's.
    headers.set("x-visitor-ip", request.headers.get("cf-connecting-ip") ?? "");
    return relay(fetch(ANALYTICS + url.pathname + url.search, {
      method: request.method,
      headers,
      body: request.method === "POST" ? request.body : null,
    }));
  },
};

// The privacy policy promises that nothing about visitors sending Global Privacy Control or Do Not Track is
// collected; their page views are only counted. The visit script still loads so its page view can be counted.
function optedOut(request, url, ctx) {
  if (url.pathname === "/-/ux.js") return relay(fetch(ANALYTICS + "/-/ux.js"));
  if (url.pathname === "/-/ux" && request.method === "POST") {
    ctx.waitUntil(countOptedOut());
    return new Response("{}", { headers: { "content-type": "application/json", "cache-control": "no-store" } });
  }
  return new Response(null, NOTHING);
}

// An event with no address, browser, page or location: all Umami learns is that an opted-out page view happened.
function countOptedOut() {
  return fetch(ANALYTICS + "/-/ux", {
    method: "POST",
    headers: { "content-type": "application/json", "user-agent": "Mozilla/5.0 (opted out)", "x-visitor-ip": "0.0.0.0" },
    body: JSON.stringify({
      type: "event",
      payload: { website: WEBSITE_ID, hostname: "beeswax.getflourish.org", url: "/", name: "Opted out" },
    }),
  }).catch(() => {});
}

async function relay(pending) {
  const upstream = await pending;
  const headers = new Headers();
  for (const name of ["content-type", "cache-control"]) {
    const value = upstream.headers.get(name);
    if (value) headers.set(name, value);
  }
  return new Response(upstream.body, { status: upstream.status, headers });
}
