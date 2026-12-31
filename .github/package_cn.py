"""Validate the release, normalize ZIP paths and include redistribution notices."""
from pathlib import Path
import json, re, hashlib
from zipfile import ZipFile, ZIP_DEFLATED
from io import BytesIO

name = "InventoryTools"
project = Path(name)
dist = project / "bin/Release" / name
archive = dist / "latest.zip"
manifest = json.loads((dist / (name + ".json")).read_bytes())
assert manifest["InternalName"] == name and manifest["DalamudApiLevel"] == 15
state = json.loads(Path(".github/cn-state.json").read_bytes())
assert manifest["AssemblyVersion"] == state["version"]
assert "简体中文" in manifest["Name"]
with ZipFile(BytesIO(archive.read_bytes())) as z:
    assert z.testzip() is None
    files = {i.orig_filename.replace("\\", "/"): z.read(i) for i in z.infolist()}
    assert len(files) == len(z.infolist())
assert files[name + ".dll"].startswith(b"MZ")
assert json.loads(files[name + ".json"]) == manifest
assert not any(p.startswith("/") or ".." in p.split("/") or ":" in p for p in files)
assert "CriticalCommonLib.dll" in files and "CHANGELOG.md" in files
notes = files["CHANGELOG.md"].decode("utf-8-sig")
assert tuple(map(int, ("1." + re.search(r"(?m)^## \[(\d+\.\d+\.\d+)\]", notes)[1]).split("."))) <= tuple(map(int, manifest["AssemblyVersion"].split(".")))
for f in ["LICENSE", "中文说明.md"]:
    files[f] = Path(f).read_bytes()
with ZipFile(archive, "w", ZIP_DEFLATED, compresslevel=9) as z:
    for p, data in sorted(files.items()):
        if not p.lower().endswith((".pdb", ".zip")):
            z.writestr(p, data)
with ZipFile(archive) as z:
    assert z.testzip() is None
print(name, manifest["AssemblyVersion"], hashlib.sha256(archive.read_bytes()).hexdigest())
