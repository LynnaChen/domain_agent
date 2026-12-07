"""Package only the tested changes layered onto the field machine's existing ARM64 image."""
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED


def main():
    root = Path(__file__).resolve().parents[1]
    adapter = root / "deploy/field-preflight"
    # This recipe reproduces the old flat-package release from its frozen field kit.
    kit = root / ".radar5/release-0.2.1-arm64"
    files = {name: (adapter / name).read_bytes() for name in ("Dockerfile", "README.md")}
    files["compat/connector.py"] = (kit / "compat/connector.py").read_bytes()
    for name in ("business_agent.py", "business_types.py", "report_preflight.py"):
        files["radar5/" + name] = (kit / "radar5" / name).read_bytes()
    files["SHA256SUMS"] = "".join(f"{sha256(data).hexdigest()}  {name}\n"
                                  for name, data in sorted(files.items())).encode()
    dest = root / "dist/marvell-field-preflight-rc1.zip"
    dest.parent.mkdir(exist_ok=True)
    temp = dest.with_suffix(".tmp")
    with ZipFile(temp, "w", ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    with ZipFile(temp) as archive:
        if any(archive.read(name) != data for name, data in files.items()):
            raise ValueError("Candidate package content mismatch")
    temp.replace(dest)
    print(dest, sha256(dest.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
