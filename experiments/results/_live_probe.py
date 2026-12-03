import os, sys, threading, subprocess, time
from pathlib import Path
sys.path.insert(0, ".")
from http.server import ThreadingHTTPServer
from tools.server_panel import Handler
import tempfile
tmp = Path(tempfile.mkdtemp())
os.environ["HV_STATE"] = str(tmp)
srv = ThreadingHTTPServer(("127.0.0.1", 8791), Handler)
t = threading.Thread(target=srv.serve_forever, daemon=True); t.start()
import urllib.request
html = urllib.request.urlopen("http://127.0.0.1:8791/panel").read().decode("utf-8")
inject = """<script>
window.addEventListener('load', function(){
  var a = document.querySelectorAll('.seg a')[1];
  document.title = 'CLICKED_HREF=' + a.href;
  a.click();
});
</script>"""
Path("experiments/results/_live_click.html").write_text(html.replace("</body>", inject+"</body>"), encoding="utf-8")
# 直接用 urllib 验证带 since 的请求
for u in ["/panel?since=2026-11-12", "/panel?fragment=1&since=2026-11-12", "/panel"]:
    r = urllib.request.urlopen("http://127.0.0.1:8791"+u)
    body = r.read().decode("utf-8")
    print(u, "->", r.status, len(body), "含筛选生效中" if "筛选生效中" in body else "")
srv.shutdown()

