import os, sys, threading, time, urllib.request, json
from pathlib import Path
sys.path.insert(0, ".")
import tempfile
tmp = Path(tempfile.mkdtemp())
os.environ["HV_DB"] = str(tmp / "s.db")
os.environ["HV_SECRET"] = "probe"
from honeyvault.server.app import app, init_db
init_db()
from fastapi.testclient import TestClient
c = TestClient(app)
# 造审计数据：今天、3天前、7天前、30天前
import sqlite3, datetime
con = sqlite3.connect(str(tmp / "s.db"))
now = datetime.datetime.now()
for label, days in [("today",0),("d3",3),("d7",7),("d30",30)]:
    ts = (now - datetime.timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    con.execute("INSERT INTO audit(user_id,login_id,action,detail,ok,ts) VALUES (1,?,?,?,1,?)",
                ("u@x", "login", label+"-MARKER", ts))
con.commit(); con.close()
print("数据已造")
for name, url in [("全部","/panel"),("近7天","/panel?since=%s" % (now-datetime.timedelta(days=6)).strftime("%Y-%m-%d")),
                  ("近30天","/panel?since=%s" % (now-datetime.timedelta(days=29)).strftime("%Y-%m-%d"))]:
    r = c.get(url)
    body = r.text
    print(name, r.status_code, "marker:", [m for m in ("today-MARKER","d3-MARKER","d7-MARKER","d30-MARKER") if m in body])

