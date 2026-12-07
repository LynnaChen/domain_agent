"""Small durable event recorder for one isolated probe run."""
import json
from pathlib import Path


class Journal:
    def __init__(self, path: Path, run_id: str):
        self.path = path
        self.run_id = run_id
        self.sequence = 0
        path.touch(exist_ok=False)

    def append(self, kind: str, **payload):
        self.sequence += 1
        entry = dict(schema_version=1, run_id=self.run_id, seq=self.sequence,
                     event_id=f"{self.run_id}/{self.sequence}", kind=kind, payload=payload)
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return entry
