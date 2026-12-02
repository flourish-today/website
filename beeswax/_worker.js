// Serves the site's visitor analytics (self-hosted Umami) from the site's own address.
// _routes.json sends only /-/ here; everything else is a static file.
const ANALYTICS = "https://forgejo.sungrazing-parrotfish.ts.net";
const PASSED_ON = ["content-type", "user-agent", "accept-language", "x-umami-cache"];

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (!url.pathname.startsWith("/-/")) return env.ASSETS.fetch(request);
    if (request.method !== "GET" && request.method !== "POST") return new Response(null, { status: 405 });

    const headers = new Headers();
    for (const name of PASSED_ON) {
      const value = request.headers.get(name);
      if (value) headers.set(name, value);
    }
    // Umami would otherwise see Cloudflare's address instead of the visitor's.
    headers.set("x-visitor-ip", request.headers.get("cf-connecting-ip") ?? "");

    const upstream = await fetch(ANALYTICS + url.pathname + url.search, {
      method: request.method,
      headers,
      body: request.method === "POST" ? request.body : null,
    });
    const response = new Headers();
    for (const name of ["content-type", "cache-control"]) {
      const value = upstream.headers.get(name);
      if (value) response.set(name, value);
    }
    return new Response(upstream.body, { status: upstream.status, headers: response });
  },
};
