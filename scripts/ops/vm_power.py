"""One-click power for the demo VM: a local page (127.0.0.1 only) that stops or starts the Oracle instance.

Stop is SOFTSTOP: the OS shuts down cleanly, so the app's containers come back by themselves on Start. With the VM
off nothing calls Gemini, Groq, Tavily or Resend. Uses ~/.oci/config (API signing key); no OCI SDK or CLI.

    uv run python scripts/ops/vm_power.py [--name everydoc-demo] [--profile DEFAULT]
"""

import argparse
import base64
import configparser
import email.utils
import hashlib
import http.server
import json
import secrets
import webbrowser
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

API = "/20160918"


class Oci:
    """Signed calls to the OCI Compute API (HTTP Signatures, rsa-sha256), as the OCI docs specify."""

    def __init__(self, profile: str) -> None:
        cfg = configparser.ConfigParser()
        cfg.read(Path.home() / ".oci" / "config")
        c = cfg[profile]
        self.tenancy, self.region = c["tenancy"], c["region"]
        self.key_id = f"{c['tenancy']}/{c['user']}/{c['fingerprint']}"
        key = serialization.load_pem_private_key(Path(c["key_file"]).expanduser().read_bytes(), password=None)
        if not isinstance(key, rsa.RSAPrivateKey):
            raise SystemExit("~/.oci key_file must be an RSA private key")
        self.key = key
        self.host = f"iaas.{self.region}.oraclecloud.com"

    def call(self, method: str, path: str) -> Any:
        date = email.utils.formatdate(usegmt=True)
        headers = {"date": date, "host": self.host}
        signed = ["(request-target)", "host", "date"]
        if method == "POST":  # empty body: OCI still wants its hash, type and length signed
            headers |= {
                "x-content-sha256": base64.b64encode(hashlib.sha256(b"").digest()).decode(),
                "content-type": "application/json",
                "content-length": "0",
            }
            signed += ["x-content-sha256", "content-type", "content-length"]
        lines = [f"(request-target): {method.lower()} {path}"] + [f"{h}: {headers[h]}" for h in signed[1:]]
        sig = self.key.sign("\n".join(lines).encode(), padding.PKCS1v15(), hashes.SHA256())
        headers["authorization"] = (
            f'Signature version="1",keyId="{self.key_id}",algorithm="rsa-sha256",'
            f'headers="{" ".join(signed)}",signature="{base64.b64encode(sig).decode()}"'
        )
        r = httpx.request(method, f"https://{self.host}{path}", headers=headers, content=b"", timeout=30)
        if r.status_code >= 300:
            raise RuntimeError(f"OCI {r.status_code}: {r.json().get('message', r.text)[:200]}")
        return r.json()

    def instance(self, name: str) -> dict[str, Any]:
        q = urlencode({"compartmentId": self.tenancy, "displayName": name}, quote_via=quote)
        live = [i for i in self.call("GET", f"{API}/instances?{q}") if i["lifecycleState"] != "TERMINATED"]
        if len(live) != 1:
            raise RuntimeError(f"expected one instance named {name!r} in the root compartment, found {len(live)}")
        found: dict[str, Any] = live[0]
        return found

    def action(self, instance_id: str, action: str) -> dict[str, Any]:
        result: dict[str, Any] = self.call("POST", f"{API}/instances/{quote(instance_id)}?action={action}")
        return result


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>EveryDoc VM power</title>
<style>
  body{font:15px/1.5 system-ui,sans-serif;background:#faf8f5;color:#222}
  body{display:grid;place-items:center;height:100vh;margin:0}
  main{width:340px;text-align:center}
  h1{font-size:18px;font-weight:600;margin:0 0 4px}
  .state{margin:16px 0 24px;font-size:14px;color:#666}
  .dot{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:6px;background:#bbb}
  .RUNNING .dot{background:#2e8b57}.STOPPED .dot{background:#b33}.STOPPING .dot,.STARTING .dot{background:#d9a400}
  button{width:100%;height:48px;border:0;border-radius:10px;font-size:15px;font-weight:600;cursor:pointer}
  #stop{background:#a8563a;color:#fff}#start{background:#222;color:#fff;margin-top:10px}
  button:disabled{opacity:.4;cursor:default}
  .note{font-size:12px;color:#888;margin-top:18px}.err{color:#b33;font-size:13px;min-height:18px;margin-top:10px}
</style></head><body><main>
<h1>EveryDoc demo VM</h1><div class="state" id="state"><span class="dot"></span><span id="label">Checking…</span></div>
<button id="stop">Stop everything</button><button id="start">Start</button>
<div class="err" id="err"></div>
<p class="note">Stop shuts the OS down cleanly; the app's containers come back on Start.<br>
With the VM off, nothing calls Gemini, Groq, Tavily or Resend. Files in R2 stay.</p>
<script>
const K = "__SECRET__";
const $ = (id) => document.getElementById(id);
async function api(path, method = "GET") {
  const r = await fetch(path, { method, headers: { "X-Key": K } });
  const j = await r.json(); if (!r.ok) throw new Error(j.error || r.status); return j;
}
function show(s) {
  $("state").className = "state " + s; $("label").textContent = s.charAt(0) + s.slice(1).toLowerCase();
  $("stop").disabled = s !== "RUNNING"; $("start").disabled = s !== "STOPPED";
}
async function refresh() {
  try { show((await api("/state")).state); $("err").textContent = ""; } catch (e) { $("err").textContent = e.message; }
}
async function act(a) {
  if (a === "SOFTSTOP" && !confirm("Shut down the EveryDoc VM? The site goes offline until you press Start.")) return;
  $("stop").disabled = $("start").disabled = true;
  try { show((await api("/" + a, "POST")).state); } catch (e) { $("err").textContent = e.message; }
}
$("stop").onclick = () => act("SOFTSTOP"); $("start").onclick = () => act("START");
refresh(); setInterval(refresh, 5000);
</script></main></body></html>"""


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--name", default="everydoc-demo", help="the instance's display name")
    ap.add_argument("--profile", default="DEFAULT", help="profile in ~/.oci/config")
    a = ap.parse_args()
    oci = Oci(a.profile)
    secret = secrets.token_urlsafe(24)

    class Handler(http.server.BaseHTTPRequestHandler):
        def reply(self, code: int, body: str, kind: str = "application/json") -> None:
            data = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def guarded(self, run: Any) -> None:
            if self.headers.get("X-Key") != secret:  # a per-run secret: other local pages can't drive this
                return self.reply(403, json.dumps({"error": "forbidden"}))
            try:
                self.reply(200, json.dumps({"state": run()}))
            except Exception as e:  # noqa: BLE001  (shown on the page)
                self.reply(502, json.dumps({"error": str(e)}))

        def do_GET(self) -> None:  # noqa: N802 (http.server API)
            if self.path == f"/?k={secret}":
                return self.reply(200, PAGE.replace("__SECRET__", secret), "text/html; charset=utf-8")
            if self.path == "/state":
                return self.guarded(lambda: oci.instance(a.name)["lifecycleState"])
            self.reply(404, json.dumps({"error": "not found"}))

        def do_POST(self) -> None:  # noqa: N802
            act = self.path.lstrip("/")
            if act not in ("SOFTSTOP", "START"):
                return self.reply(404, json.dumps({"error": "not found"}))
            self.guarded(lambda: oci.action(oci.instance(a.name)["id"], act)["lifecycleState"])

        def log_message(self, *args: Any) -> None:  # quiet: the page shows what happens
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    url = f"http://127.0.0.1:{server.server_port}/?k={secret}"
    print(f"VM power page: {url}  (Ctrl-C to quit)")
    webbrowser.open(url)
    server.serve_forever()


if __name__ == "__main__":
    main()
