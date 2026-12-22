"""Local signature endpoint. TLS context required for non-loopback use."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
import secrets

PAGE = """<!doctype html><html lang="fr"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Vanwa — Signature</title>
<style>body{background:#171b22;color:white;font:18px sans-serif;max-width:600px;margin:20px auto;padding:16px}input,select,button{font:inherit;padding:10px;margin:8px 0;max-width:100%;box-sizing:border-box}canvas{background:white;width:100%;height:220px;touch-action:none}button{background:#c47a2c;color:black;border:0}label{display:block}</style>
<h1>Vanwa — Signature</h1><p>Prise de connaissance des rapports référencés. Cette signature ne certifie pas un effacement physique.</p>
<form id="form"><label>Nom <input id="surname" required maxlength="120"></label>
<label>Prénom <input id="given" required maxlength="120"></label>
<label>Qualité <select id="role"><option value="technician">Technicien</option><option value="client_representative">Représentant du client</option></select></label>
<canvas id="pad" width="600" height="300"></canvas><button type="button" id="clear">Effacer le tracé</button>
<label><input type="checkbox" id="accepted" required> Je confirme avoir pris connaissance des rapports référencés.</label>
<button id="submit">Signer</button></form><p id="status" role="status"></p>
<script>
const pad=document.getElementById('pad'),ctx=pad.getContext('2d');let strokes=[],active=null;
function point(e){let r=pad.getBoundingClientRect();return [Math.max(0,Math.min(1,(e.clientX-r.left)/r.width)),Math.max(0,Math.min(1,(e.clientY-r.top)/r.height))]}
pad.onpointerdown=e=>{if(active!==null)return;pad.setPointerCapture(e.pointerId);active=e.pointerId;strokes.push([point(e)]);};
pad.onpointermove=e=>{if(active!==e.pointerId)return;let s=strokes.at(-1),a=s.at(-1),b=point(e);s.push(b);ctx.beginPath();ctx.lineWidth=3;ctx.moveTo(a[0]*600,a[1]*300);ctx.lineTo(b[0]*600,b[1]*300);ctx.stroke();};
pad.onpointerup=pad.onpointercancel=()=>{active=null};
document.getElementById('clear').onclick=()=>{strokes=[];active=null;ctx.clearRect(0,0,600,300)};
document.getElementById('form').onsubmit=async e=>{e.preventDefault();let b=document.getElementById('submit'),s=document.getElementById('status');b.disabled=true;try{let r=await fetch(location.pathname,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({surname:document.getElementById('surname').value,given_name:document.getElementById('given').value,role:document.getElementById('role').value,accepted:document.getElementById('accepted').checked,strokes})});if(!r.ok)throw Error('Signature refusée');s.textContent='Signature enregistrée.';}catch(e){s.textContent=e.message;b.disabled=false}};
</script></html>"""

def start_server(session, persist, host="127.0.0.1", port=8767, tls=None):
    if host not in ("127.0.0.1", "localhost") and tls is None:
        raise ValueError("TLS obligatoire hors boucle locale")
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def reply(self, status, body, kind="text/plain"):
            self.send_response(status)
            self.send_header("Content-Type", kind+"; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def authorized(self):
            return secrets.compare_digest(urlsplit(self.path).path, "/"+session.token)
        def do_GET(self):
            if not self.authorized() or session.closed:
                return self.reply(404,b"Not found")
            self.reply(200,PAGE.encode(),"text/html")
        def do_POST(self):
            if not self.authorized():
                return self.reply(404,b"Not found")
            try:
                size=int(self.headers.get("Content-Length","0"))
                if not 0<size<=1000000 or self.headers.get_content_type()!="application/json":
                    raise ValueError()
                data=json.loads(self.rfile.read(size))
                session.submit(session.token, persist=persist, **data)
            except (ValueError,TypeError,PermissionError):
                return self.reply(400,b"Signature refused")
            except OSError:
                return self.reply(503,b"Storage unavailable")
            self.reply(200,b"OK")
    server=ThreadingHTTPServer((host,port),Handler)
    if tls is not None:
        server.socket=tls.wrap_socket(server.socket,server_side=True)
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    return server
