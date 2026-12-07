"""Operate the loopback handoff installation. Never reads or writes a production database."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import threading
import time
from urllib.parse import quote

import httpx
import psycopg
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / ".radar5"
PRIVATE = RUN / "private"
PG = RUN / "postgres-bin/bin"
DATA = PRIVATE / "pgdata"
PY = ROOT / ".venv/Scripts/python.exe"
PORTS = {"connector":18766,"agent":18765,"site":18767}
ARTICLES = {
    510301: ("澜岳热控发布三月 A 冷板送样公告","2026-03-03",
        "澜岳热控于三月三日公告，A 冷板已向服务器客户交付工程样品，用于液冷系统热阻和密封验证。"
        "本次仅为送样，客户验收与商业批量交付尚未确认。此次未公布行业总体或与同行在同一工况下的对照试验。"),
    510701: ("澜岳热控七月液冷产品交付及批次清单","2026-07-07",
        "澜岳热控于七月七日宣布，公司完成面向数据中心服务器的首批液冷产品商业交付。\n\n"
        "随公告发布的本批次交付清单列明：本批唯一产品型号为 B 冷板，用于服务器液冷系统。"
        "清单未披露 A 冷板的后续商业交付情况。未提供行业覆盖率、同行测量条件或相同工况对照数据。")
}


def secret_values():
    path = PRIVATE / "local.json"
    if not path.exists():
        PRIVATE.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            # Protect local passwords even on a clean installation.
            sid = subprocess.check_output(["powershell","-NoProfile","-Command",
                "[Security.Principal.WindowsIdentity]::GetCurrent().User.Value"], text=True).strip()
            subprocess.run(["icacls",str(PRIVATE),"/inheritance:r","/grant:r",f"*{sid}:(OI)(CI)F"],check=True,
                           stdout=subprocess.DEVNULL)
        data = {k:secrets.token_urlsafe(32) for k in ("db","connector","agent")}
        with path.open("x", encoding="utf-8") as f:
            json.dump(data, f)
    return json.loads(path.read_text(encoding="utf-8"))


def db_url(name, *, sqlalchemy=False):
    if name not in {"postgres","radar5_memory","radar5_site"}:
        raise ValueError("Unrecognized local database")
    prefix = "postgresql+psycopg" if sqlalchemy else "postgresql"
    return f"{prefix}://radar_local:{quote(secret_values()['db'])}@127.0.0.1:55435/{name}"


def pg_running():
    if not (DATA / "PG_VERSION").is_file():
        return False
    return subprocess.run([PG/"pg_ctl.exe","-D",DATA,"status"],capture_output=True).returncode==0


def postgres():
    s = secret_values()
    if not (DATA/"PG_VERSION").exists():
        password = PRIVATE / "bootstrap.pw"
        password.write_text(s["db"]+"\n",encoding="ascii")
        try:
            subprocess.run([PG/"initdb.exe","-D",DATA,"-U","radar_local","--pwfile",password,
                            "-A","scram-sha-256","--encoding=UTF8","--locale=C"],check=True)
        finally:
            password.unlink(missing_ok=True)
    if not pg_running():
        subprocess.run([PG/"pg_ctl.exe","-D",DATA,"-l",PRIVATE/"postgres.log","-o",
                        "-h 127.0.0.1 -p 55435","-w","start"],check=True)


def setup():
    postgres()
    with psycopg.connect(db_url("postgres"),autocommit=True) as db:
        from psycopg import sql
        for name in ("radar5_memory","radar5_site"):
            if not db.execute("SELECT 1 FROM pg_database WHERE datname=%s",(name,)).fetchone():
                db.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    with psycopg.connect(db_url("radar5_site")) as db:
        for ddl in (
            "CREATE TABLE IF NOT EXISTS source(id integer PRIMARY KEY, raw_text text, fetch_date timestamptz, updated_at timestamptz)",
            "CREATE TABLE IF NOT EXISTS content(id integer PRIMARY KEY,title text,url text,publish_date timestamptz,full_text text,status text,source_id integer REFERENCES source(id))",
            "CREATE TABLE IF NOT EXISTS content_feedback(id integer PRIMARY KEY,content_id integer,feedback_type text,note text,learned_rule text,created_at timestamptz)",
            "CREATE TABLE IF NOT EXISTS agent_memory_rule(id integer PRIMARY KEY,agent_scope text,rule_type text,title text,rule_text text,priority text,enabled boolean,source_feedback_id integer,updated_at timestamptz)"):
            db.execute(ddl)
        for num,(title,day,body) in ARTICLES.items():
            stamp = day+"T12:00:00+00:00"
            db.execute("INSERT INTO source VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",(num,body,stamp,stamp))
            db.execute("INSERT INTO content VALUES (%s,%s,%s,%s,%s,'public',%s) ON CONFLICT DO NOTHING",
                       (num,title,f"http://127.0.0.1:18767/news/{num}",stamp,json.dumps({"kind":"monitored_site"}),num))
    sys.path.insert(0,str(ROOT.parent/"connector"))
    from connector_app.database import initialize
    from sqlalchemy import create_engine
    engine=create_engine(db_url("radar5_site",sqlalchemy=True))
    initialize(engine); engine.dispose()
    from radar5.retrieval.business_store import RadarStore
    store=RadarStore(db_url("radar5_memory",sqlalchemy=True))
    store.initialize(); store.engine.dispose()
    print("Dedicated site and memory databases ready; only two test articles seeded.")


def config():
    data = dotenv_values(ROOT.parent/".env",interpolate=False,encoding="utf-8-sig")
    for key in ("RADAR_LLM_MODEL","RADAR_LLM_BASE_URL","RADAR_LLM_API_KEY"):
        if not data.get(key): raise ValueError("Missing "+key)
        os.environ[key]=data[key]
    selected=PRIVATE/"model-id.txt"
    if selected.exists(): os.environ["RADAR_LLM_MODEL"]=selected.read_text().strip()
    for file in (ROOT.parent/"demo_4/.env",ROOT.parent/"demo_3/.env",ROOT.parent/".env"):
        if file.exists():
            token=dotenv_values(file,interpolate=False,encoding="utf-8-sig").get("TAVILY_API_KEY")
            if token: os.environ["TAVILY_API_KEY"]=token; break
    s=secret_values()
    os.environ.update(EXPERT_SHARED_TOKEN=s["agent"], CONNECTOR_TOKEN=s["connector"],
        EXPERT_AGENT_URL="http://127.0.0.1:18765", CONNECTOR_URL="http://127.0.0.1:18766/v1",
        CONNECTOR_DATABASE_URL=db_url("radar5_site",sqlalchemy=True),
        RADAR_MEMORY_DATABASE_URL=db_url("radar5_memory",sqlalchemy=True),
        AGENT_POLICY_DIR=str(ROOT.parent/"integration/knowledge-graph/agent/policies"),
        AGENT_DATA_DIR=str(PRIVATE), AGENT_DELIVERY_ENABLED="true",
        RADAR_FALLBACK_MODELS="google/gemma-4-31b-it:free,nvidia/nemotron-3.5-lightning:free",
        RADAR_MAX_MODEL_CALLS="20", RADAR_ARTICLE_LIFETIME_CALLS="20",
        LANGSMITH_TRACING="false", LANGCHAIN_TRACING_V2="false")


def serve(name, generation):
    import uvicorn
    config()
    if name=="connector":
        sys.path.insert(0,str(ROOT.parent/"connector"))
        from connector_app.app import application
        app=application()
    elif name=="agent":
        from radar5.api.business_api import application
        app=application()
    else:
        from importlib.util import spec_from_file_location,module_from_spec
        sys.path.insert(0,str(ROOT/"local_site"))
        spec=spec_from_file_location("radar_handoff_site",ROOT/"local_site/site.py")
        module=module_from_spec(spec); spec.loader.exec_module(module)
        app=module.app
    server=uvicorn.Server(uvicorn.Config(app,host="127.0.0.1",port=PORTS[name],access_log=False))
    marker=PRIVATE/(name+".run")
    def watch():
        while marker.exists() and marker.read_text().strip()==generation: time.sleep(.5)
        server.should_exit=True
    threading.Thread(target=watch,daemon=True).start()
    server.run()


def health(name):
    path="/" if name=="site" else "/health"
    try:
        return httpx.get(f"http://127.0.0.1:{PORTS[name]}{path}",timeout=1,trust_env=False).status_code==200
    except httpx.HTTPError:
        return False


def start():
    setup()
    for name in PORTS:
        if health(name): continue
        gen=secrets.token_hex(12)
        (PRIVATE/(name+".run")).write_text(gen)
        with (PRIVATE/(name+".log")).open("ab") as log:
            proc=subprocess.Popen([PY,"-I",__file__,"serve",name,gen],cwd=ROOT,stdout=log,stderr=log,
                stdin=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
        for _ in range(90):
            if health(name): break
            if proc.poll() is not None: raise RuntimeError(name+" failed; inspect private service log")
            time.sleep(.5)
        else: raise RuntimeError(name+" startup timeout")
        print(name,"ready",PORTS[name],flush=True)


def stop():
    for name in ("site","agent","connector"):
        marker=PRIVATE/(name+".run")
        if marker.exists(): marker.unlink()
        for _ in range(120):
            if not health(name): break
            time.sleep(.5)
        else: raise RuntimeError(name+" is still running")
    if pg_running(): subprocess.run([PG/"pg_ctl.exe","-D",DATA,"-m","fast","-w","stop"],check=True)


def submit(index, attempt=1):
    if index not in ARTICLES: raise ValueError("Only the two authorized local articles")
    url=f"http://127.0.0.1:{PORTS['site']}/api/expert-agent/jobs"
    r=httpx.post(url,json={"request_id":"demo5-live-"+str(index)+(f"-attempt-{attempt}" if attempt>1 else ""),"content_id":index},timeout=30,trust_env=False)
    r.raise_for_status(); print(json.dumps(r.json(),ensure_ascii=True))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command",choices=["setup","start","stop","status","submit","serve"])
    parser.add_argument("args",nargs="*")
    a=parser.parse_args()
    if a.command=="serve": serve(*a.args)
    elif a.command=="submit": submit(*map(int,a.args))
    elif a.command=="status": print(json.dumps({**{n:health(n) for n in PORTS},"postgres":pg_running()}))
    else: {"setup":setup,"start":start,"stop":stop}[a.command]()
