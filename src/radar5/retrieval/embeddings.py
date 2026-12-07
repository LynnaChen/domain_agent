"""Explicit embedding transport, durable cache and separately metered requests."""
from contextlib import closing
import hashlib
import json
import math
import sqlite3
from typing import Literal
from pydantic import Field
from pathlib import Path
from pydantic import BaseModel, ConfigDict
from radar5.domain.website_contracts import digest


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


def canonical(value):
    return json.dumps(value, separators=(",", ":"), allow_nan=False)


class EmbeddingConfig(Strict):
    provider: str = Field(min_length=1)
    model: str = Field(min_length=1)
    model_version: str = Field(min_length=1)
    dimension: int = Field(ge=1, le=65536)
    preprocessing_version: Literal['exact-utf8-v1'] = 'exact-utf8-v1'

    @property
    def identity(self):return digest(self.model_dump(mode='json'))


class EmbeddingBudget(Strict):
    budget_id: str = Field(min_length=1)
    max_calls: int = Field(ge=0)
    max_items: int = Field(ge=0)
    max_characters: int = Field(ge=0)
    max_retries: int = Field(default=0, ge=0, le=2)


class EmbeddingBudgetExceeded(RuntimeError):pass


class OpenAIEmbeddingProvider:
    """OpenAI-compatible HTTP protocol; caller owns transport, key and endpoint."""
    def __init__(self, client, *, endpoint, api_key, model):
        from urllib.parse import urlsplit
        parsed=urlsplit(endpoint)
        if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError('Embedding endpoint must be an explicit credential-free HTTPS URL')
        self.client,self.endpoint,self.api_key,self.model=client,endpoint.rstrip('/'),api_key,model

    def embed(self, texts, *, purpose):
        response=self.client.post(self.endpoint+'/embeddings',headers={'Authorization':'Bearer '+self.api_key},
            json={'model':self.model,'input':texts,'encoding_format':'float'},timeout=60)
        response.raise_for_status()
        data=response.json()['data']
        if sorted(item['index'] for item in data)!=list(range(len(texts))):
            raise ValueError('Embedding response indices are incomplete or duplicated')
        return [item['embedding'] for item in sorted(data,key=lambda item:item['index'])]


class EmbeddingClient:
    def __init__(self, cache_path, *, config, budget, provider, access):
        self.path=Path(cache_path)
        self.config=EmbeddingConfig.model_validate(config)
        self.budget=EmbeddingBudget.model_validate(budget)
        self.provider,self.access=provider,access

    def initialize(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db,db:
            db.executescript('''CREATE TABLE IF NOT EXISTS embedding_cache(cache_key TEXT PRIMARY KEY,vector_json TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS embedding_budgets(budget_id TEXT PRIMARY KEY,identity_hash TEXT NOT NULL,calls INTEGER NOT NULL,items INTEGER NOT NULL,characters INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS embedding_attempts(id INTEGER PRIMARY KEY AUTOINCREMENT,budget_id TEXT NOT NULL,purpose TEXT NOT NULL,item_count INTEGER NOT NULL,characters INTEGER NOT NULL,status TEXT NOT NULL);''')
            identity=digest({'budget':self.budget.model_dump(mode='json'),'embedding':self.config.model_dump(mode='json')})
            old=db.execute('SELECT identity_hash FROM embedding_budgets WHERE budget_id=?',(self.budget.budget_id,)).fetchone()
            if old and old[0]!=identity:raise ValueError('Embedding budget identity cannot be reset or changed')
            db.execute('INSERT OR IGNORE INTO embedding_budgets VALUES (?,?,0,0,0)',(self.budget.budget_id,identity))

    def _authorize(self, source_ids):
        if not source_ids:raise PermissionError('Embedding requires an explicit authorized source scope')
        for source in source_ids:
            try:allowed=self.access is not None and self.access(source,'EMBED') is True
            except Exception:allowed=False
            if not allowed:raise PermissionError('Current source access denies embedding')

    def _vectors(self, values, count):
        if not isinstance(values,list) or len(values)!=count:raise ValueError('Embedding response count mismatch')
        checked=[]
        for vector in values:
            if (not isinstance(vector,list) or len(vector)!=self.config.dimension
                or any(type(x) not in (int,float) or not math.isfinite(x) for x in vector)):
                raise ValueError('Invalid embedding dimensions or nonfinite values')
            checked.append([float(x) for x in vector])
        return checked

    def _reserve(self,purpose,texts):
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute('BEGIN IMMEDIATE')
            calls,items,characters=db.execute('SELECT calls,items,characters FROM embedding_budgets WHERE budget_id=?',(self.budget.budget_id,)).fetchone()
            size=sum(len(t) for t in texts)
            if (calls+1>self.budget.max_calls or items+len(texts)>self.budget.max_items
                or characters+size>self.budget.max_characters):raise EmbeddingBudgetExceeded('Embedding budget exhausted')
            db.execute('UPDATE embedding_budgets SET calls=calls+1,items=items+?,characters=characters+? WHERE budget_id=?',(len(texts),size,self.budget.budget_id))
            return db.execute("INSERT INTO embedding_attempts(budget_id,purpose,item_count,characters,status) VALUES (?,?,?,?,'STARTED')",(self.budget.budget_id,purpose,len(texts),size)).lastrowid

    def _embed(self,texts,source_ids,purpose):
        self._authorize(source_ids)
        if any(not isinstance(t,str) or not t.strip() for t in texts):raise ValueError('Embedding input must be nonempty text')
        self.initialize()
        keys=[digest({'configuration':self.config.identity,'purpose':purpose,'content_hash':hashlib.sha256(t.encode()).hexdigest()}) for t in texts]
        with closing(sqlite3.connect(self.path)) as db:
            found={key:json.loads(row[0]) for key in keys if (row:=db.execute('SELECT vector_json FROM embedding_cache WHERE cache_key=?',(key,)).fetchone())}
        missing=list(dict.fromkeys(key for key in keys if key not in found))
        if missing:
            batch=[texts[keys.index(key)] for key in missing]
            for retry in range(self.budget.max_retries+1):
                self._authorize(source_ids)  # Before every external attempt, including retries.
                attempt=self._reserve(purpose,batch)
                try:values=self._vectors(self.provider.embed(batch,purpose=purpose),len(batch))
                except Exception:
                    with closing(sqlite3.connect(self.path)) as db,db:db.execute("UPDATE embedding_attempts SET status='FAILED' WHERE id=?",(attempt,))
                    if retry==self.budget.max_retries:raise
                else:
                    with closing(sqlite3.connect(self.path)) as db,db:
                        db.executemany('INSERT OR IGNORE INTO embedding_cache VALUES (?,?)',[(key,canonical(vector)) for key,vector in zip(missing,values)])
                        db.execute("UPDATE embedding_attempts SET status='SUCCESS' WHERE id=?",(attempt,))
                    found.update(zip(missing,values));break
        self._authorize(source_ids)
        return self._vectors([found[key] for key in keys],len(texts))

    def embed_documents(self, documents):
        return self._embed([d['text'] for d in documents],[d['source_id'] for d in documents],'DOCUMENT') if documents else []

    def embed_query(self, query, *, source_ids):return self._embed([query],source_ids,'QUERY')[0]

    def usage(self):
        self.initialize()
        with closing(sqlite3.connect(self.path)) as db:
            row=db.execute('SELECT calls,items,characters FROM embedding_budgets WHERE budget_id=?',(self.budget.budget_id,)).fetchone()
        return dict(zip(('calls','items','characters'),row))

# Anonymous, pinned ONNX export. The cache can be reused with the network disabled.
MODEL_REPO = "Xenova/multilingual-e5-small"
MODEL_REVISION = "761b726dd34fb83930e26aab4e9ac3899aa1fa78"
MODEL_FILES = {
    "tokenizer.json": "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
    "onnx/model_quantized.onnx": "f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193",
}


def model_file(directory, relative):
    import os
    import tempfile
    import httpx

    directory.mkdir(parents=True, exist_ok=True)
    target = directory / Path(relative).name
    expected = MODEL_FILES[relative]
    if target.exists():
        with target.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() == expected:
                return target
    endpoint = os.getenv("HF_ENDPOINT", "https://huggingface.co").rstrip("/")
    url = f"{endpoint}/{MODEL_REPO}/resolve/{MODEL_REVISION}/{relative}"
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as out:
        temporary = Path(out.name)
    try:
        with httpx.stream("GET", url, follow_redirects=True, timeout=120) as response:
            response.raise_for_status()
            checksum = hashlib.sha256()
            with temporary.open("wb") as out:
                for part in response.iter_bytes(1024 * 1024):
                    checksum.update(part)
                    out.write(part)
        if checksum.hexdigest() != expected:
            raise ValueError("Unexpected embedding model file digest")
        temporary.replace(target)
        return target
    finally:
        temporary.unlink(missing_ok=True)


class LocalE5:
    def __init__(self, data_dir):
        from threading import Lock
        self.directory = Path(data_dir) / "models" / "e5-761b726d"
        self.session = None
        self.lock = Lock()

    def load(self):
        import os
        os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
        import onnxruntime as ort
        from tokenizers import Tokenizer
        with self.lock:
            if self.session is None:
                self.tokenizer = Tokenizer.from_file(str(model_file(self.directory, "tokenizer.json")))
                self.tokenizer.enable_truncation(max_length=512)
                self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id("<pad>"), pad_token="<pad>")
                options = ort.SessionOptions()
                options.intra_op_num_threads = 2
                options.inter_op_num_threads = 1
                options.enable_cpu_mem_arena = False
                self.session = ort.InferenceSession(str(model_file(self.directory, "onnx/model_quantized.onnx")),
                                                    options, providers=["CPUExecutionProvider"])

    def embed(self, texts, *, purpose):
        import numpy as np
        self.load()
        prefix = "query: " if purpose == "QUERY" else "passage: "
        vectors = []
        for start in range(0, len(texts), 8):
            items = self.tokenizer.encode_batch([prefix + t for t in texts[start:start+8]])
            mask = np.array([x.attention_mask for x in items], dtype=np.int64)
            inputs = {"input_ids": np.array([x.ids for x in items], dtype=np.int64),
                      "attention_mask": mask, "token_type_ids": np.zeros_like(mask)}
            hidden = self.session.run(None, {i.name: inputs[i.name] for i in self.session.get_inputs()})[0]
            pooled = (hidden * mask[:, :, None]).sum(1) / mask.sum(1)[:, None]
            vectors.extend((pooled / np.linalg.norm(pooled, axis=1, keepdims=True)).astype("float32").tolist())
        return vectors

