"""Thin website proxy. No article queries, schema mapping, or model calls."""
import os
from pathlib import Path
import httpx
from dotenv import load_dotenv
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

load_dotenv(Path(__file__).resolve().parents[2] / '.env.expert', override=False)
router = APIRouter()


class Submit(BaseModel):
    content_id: int = Field(gt=0)
    request_id: str = Field(min_length=8, max_length=128, pattern=r'^[A-Za-z0-9_-]+$')


def remote(method, path, payload=None):
    token = os.getenv('EXPERT_SHARED_TOKEN', '')
    if len(token) < 24:
        raise HTTPException(503, 'Expert Agent has not been configured')
    base = os.getenv('EXPERT_AGENT_URL', 'http://127.0.0.1:8765').rstrip('/')
    try:
        with httpx.Client(timeout=30, trust_env=False, follow_redirects=False) as client:
            response = client.request(method, base + path, json=payload, headers={'X-Expert-Token': token})
        if response.status_code >= 400:
            raise HTTPException(response.status_code if response.status_code in {404,409,422,503} else 502,
                                'Expert Agent request failed; check article availability and service state')
        return response.json()
    except httpx.HTTPError:
        raise HTTPException(503, 'Expert Agent temporarily unavailable; existing results are retained') from None


@router.post('/jobs', status_code=202)
def submit(request: Submit):
    return remote('POST', '/v1/jobs', request.model_dump())


@router.get('/jobs/{job_id}')
def status(job_id: str):
    return remote('GET', f'/v1/jobs/{job_id}')


@router.get('/jobs/{job_id}/result')
def result(job_id: str):
    return remote('GET', f'/v1/jobs/{job_id}/result')


@router.post('/jobs/{job_id}/retry-save')
def retry_save(job_id: str):
    return remote('POST', f'/v1/jobs/{job_id}/retry-save')


@router.get('/articles/{content_id}/results')
def article_results(content_id: int):
    return remote('GET', f'/v1/articles/{content_id}/results')
