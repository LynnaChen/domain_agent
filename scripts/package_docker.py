"""Create a Docker build-context zip from the previously verified business wheel."""
from hashlib import sha256
from importlib import metadata
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.markers import default_environment

root = Path(__file__).resolve().parents[1]
wheel = root / "dist/radar_demo5-0.2.0-py3-none-any.whl"
expected = (root / "evidence/business-final-wheel.sha256").read_text(encoding="utf-8-sig").strip().lower()
if sha256(wheel.read_bytes()).hexdigest() != expected:
    raise ValueError("Release wheel checksum mismatch")
env = dict(default_environment(), sys_platform="linux", os_name="posix", platform_system="Linux")
pending = [Requirement("radar-demo5==0.2.0")]
seen = set()
pins = {}
while pending:
    req = pending.pop()
    name = canonicalize_name(req.name)
    key = (name, frozenset(req.extras))
    if key in seen:
        continue
    seen.add(key)
    try:
        dist = metadata.distribution(name)
    except metadata.PackageNotFoundError:
        continue  # platform-specific packages are resolved by pip inside Linux
    if dist.version not in req.specifier:
        raise ValueError(f"Incompatible release environment for {req}")
    pins[name] = dist.version
    for raw in dist.requires or ():
        child = Requirement(raw)
        if not child.marker or any(child.marker.evaluate({**env,"extra":x}) for x in {"", *req.extras}):
            pending.append(child)
del pins["radar-demo5"]
files = {name:(root/"deploy"/name).read_text(encoding="utf-8-sig").encode()
         for name in ("Dockerfile","compose.yaml",".env.example",".dockerignore","README.md")}
files["constraints.txt"] = "".join(f"{k}=={v}\n" for k,v in sorted(pins.items())).encode()
files["dist/"+wheel.name] = wheel.read_bytes()
files["policies/default.json"] = (root.parent/"integration/knowledge-graph/agent/policies/default.json").read_bytes()
files["SHA256SUMS"] = "".join(f"{sha256(v).hexdigest()}  {k}\n" for k,v in sorted(files.items())).encode()
release = root/"dist/radar-demo5-docker-0.2.0.zip"
with ZipFile(release.with_suffix(".tmp"),"w",ZIP_DEFLATED) as z:
    for name, content in files.items():
        z.writestr(name,content)
release.with_suffix(".tmp").replace(release)
with ZipFile(release) as z:
    assert z.testzip() is None
print(release)

