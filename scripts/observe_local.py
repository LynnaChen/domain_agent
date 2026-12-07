"""Query local job, delivery and budget status without retrieving configuration secrets."""
import json
import sys
import httpx
import psycopg
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from local_radar import db_url, ARTICLES, PRIVATE


def snapshot():
    with psycopg.connect(db_url("radar5_memory")) as db:
        runs=db.execute("""SELECT article_id,id,state,delivery,result->>'stop_reason',
          result->'review'->>'model_calls',result->'review'->'evaluations'->-1->>'result'
          FROM radar5_jobs ORDER BY created_at""").fetchall()
        counts=dict(db.execute("SELECT article_id,calls FROM radar5_model_usage").fetchall())
        facts=db.execute("SELECT count(*) FROM radar5_facts").fetchone()[0]
        gaps=db.execute("SELECT count(*) FROM radar5_questions WHERE resolution IS NULL").fetchone()[0]
        edges=db.execute("SELECT count(*) FROM radar5_source_relations").fetchone()[0]
    return dict(runs=runs,consumed_calls=counts,facts=facts,open_questions=gaps,relations=edges)


if __name__=="__main__":
    print(json.dumps(snapshot(),ensure_ascii=True))
