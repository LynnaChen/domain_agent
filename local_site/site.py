"""Local handoff host. Only the two isolated demonstration articles are exposed."""
import json
import os
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import create_engine, text
from expert_agent import router

root = Path(__file__).resolve().parent
app = FastAPI(title="Local Radar handoff")
app.include_router(router,prefix="/api/expert-agent")
engine = create_engine(os.environ["CONNECTOR_DATABASE_URL"], hide_parameters=True)

@app.get("/")
def index():
    return FileResponse(root / "index.html")

@app.get("/news/{content_id}")
def news(content_id:int):
    if content_id not in {510301,510701}:
        raise HTTPException(404)
    return index()

@app.get("/app.js")
def bundle():
    return FileResponse(root / "dist/app.js",media_type="application/javascript")

@app.get("/articles/{content_id}")
def article(content_id:int):
    if content_id not in {510301,510701}:
        raise HTTPException(404)
    with engine.connect() as db:
        row=db.execute(text("SELECT c.id,c.title,s.raw_text,c.full_text FROM content c JOIN source s ON s.id=c.source_id WHERE c.id=:id"),{"id":content_id}).mappings().one()
    return {"id":row["id"],"title":row["title"],"text":row["raw_text"],"applied":json.loads(row["full_text"]).get("agent_decision")}
