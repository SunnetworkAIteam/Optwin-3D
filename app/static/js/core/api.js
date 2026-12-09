// JSON / form calls to the backend. A 401 reloads the page (the login form appears).

/**
 * Call the API. Pass `json` to send a JSON body (POST unless `method` is set).
 * Throws an Error with the server's `detail` message when the response is not OK.
 */
export async function api(url, opt = {}) {
  if (opt.json !== undefined) {
    opt = {
      ...opt,
      method: opt.method || "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(opt.json),
    };
  }
  const r = await fetch(url, opt);
  if (r.status === 401) {
    location.reload();
    throw new Error("login needed");
  }
  if (!r.ok) {
    let m = r.statusText;
    try {
      m = (await r.json()).detail || m;
    } catch (e) {}
    throw new Error(m);
  }
  return (r.headers.get("content-type") || "").includes("json") ? r.json() : r.text();
}
