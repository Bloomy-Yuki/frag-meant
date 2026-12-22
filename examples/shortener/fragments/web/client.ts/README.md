<!-- frag:readme file web/client.ts -->
# `web/client.ts`

<!-- frag:description -->
Typed API calls for the browser. They assume that the page and the API share an origin.
<!-- /frag:description -->

<!-- frag:index -->
**Language:** typescript · **Lines:** 57 · **Fragments:** 5 · **Reviewed:** 0/5 · **Source:** [client.ts](../../../web/client.ts)

| # | Fragment | Kind | Lines | Health | Risk | Reviewed | Summary |
|---|---|---|---|---|---|---|---|
| 1 | [Module-level code: `Link`, `LinkStats`, `API_BASE`](01-module-code.md) | module-code | 2–14 | 8/10 | low | ⬜ | Declares the response types and the API base path. |
| 2 | [`request()`](02-request.md) | function | 17–28 | 5/10 | medium | ⬜ | Sends a request and returns the parsed JSON. |
| 3 | [Small functions: `createLink`, `getStats`](03-createLink-and-1-more.md) | functions | 31–38 | 7/10 | low | ⬜ | Creates a link, and fetches the stats of one. |
| 4 | [`createWithRetry()`](04-createWithRetry.md) | function | 41–52 | 3/10 | medium | ⬜ | Creates a link and tries again when that fails. |
| 5 | [`shortUrl()`](05-shortUrl.md) | function | 55–57 | 7/10 | low | ⬜ | Builds the short URL that people share. |
<!-- /frag:index -->
