"""Prepare an upstream merge without write permission. Never run candidate code here."""
from pathlib import Path
import json, os, re, subprocess, sys

STATE = Path(".github/cn-state.json")
state = json.loads(STATE.read_bytes())
project = state["project"]
package = state["package"]
branch = "refs/heads/cn/api15"


def git(*args):
    return subprocess.check_output(["git", *args], text=True, encoding="utf8").strip()


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def version(value):
    require(re.fullmatch(r"[0-9]+(?:\.[0-9]+){3}", value), "Malformed version: " + value)
    result = tuple(map(int, value.split(".")))
    require(max(result) < 65535, "Version overflow")
    return result


def upstream_version(sha):
    if project == "AutoRetainer":
        source = git("show", f"{sha}:{project}/{project}.csproj")
        return re.search(r"<Version>([0-9.]+)</Version>", source)[1]
    source = git("show", f"{sha}:{project}/CHANGELOG.md")
    return "1." + re.search(r"(?m)^## \[(\d+\.\d+\.\d+)\]", source)[1]


def bump(current, upstream):
    previous = version(current)
    latest = version(upstream)
    require(previous[0] == latest[0], "Review major version migration")
    return ".".join(map(str, max(latest, previous[:3] + (previous[3]+1,))))


def changed_paths(old, new):
    # NUL-delimited output keeps non-ASCII paths literal even with core.quotePath enabled.
    raw = subprocess.check_output(["git", "diff", "--name-only", "--no-renames", "-z", old, new, "--"])
    return [p.decode("utf8") for p in raw.split(bytes(1)) if p]


def doc(path):
    return path.lower().endswith((".md", ".rst")) and not path.lower().endswith("changelog.md")


def check_ui(base):
    # Inspect new literal ImGui labels, allowing ID-only labels and translated strings.
    patch = git("diff", "--no-color", "-U0", base, "HEAD", "--", f"{project}/*.cs")
    found = []
    for line in patch.splitlines():
        if not line.startswith("+") or ".Loc(" in line:
            continue
        m = re.search(r'\b(?:ImGui|ImGuiEx)\.(?:Button|Text|TextWrapped|Checkbox|MenuItem|BeginTabItem|Selectable|SetTooltip|TextUnformatted|SmallButton)\(\s*\$?"([A-Za-z][^"]*)"', line)
        if m and not re.search(r"[\u3400-\u9fff]", m[1]):
            found.append(m[1].split("##")[0])
    require(not found, "Review new English UI text: " + repr(found[:10]))


def plan():
    base = git("rev-parse", "HEAD")
    require(base == os.environ["GITHUB_SHA"], "Unexpected checkout")
    old = state["upstream"]
    git("fetch", "--no-tags", "https://github.com/"+state["repo"]+".git", "refs/heads/"+state["branch"])
    tip = git("rev-parse", "FETCH_HEAD")
    git("merge-base", "--is-ancestor", old, base)
    git("merge-base", "--is-ancestor", old, tip)
    changes = changed_paths(old, tip)
    blocked = [p for p in changes if p.startswith(".github/") or p in (".gitmodules", ".gitattributes", "compat.py", "Directory.Build.targets")]
    require(not blocked, "Review upstream automation/build policy changes: "+repr(blocked))
    event = os.environ.get("GITHUB_EVENT_NAME")
    manual = os.getenv("MODE") == "release"
    if event == "push":
        before = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())["before"]
        if before.strip("0"):
            changed = changed_paths(before, base)
            manual |= any(not doc(p) and not p.startswith((".github/", "tests/")) for p in changed)
    release = manual or any(not doc(p) for p in changes)
    update = old != tip or release
    build = release or event in ("push", "workflow_dispatch")
    print("Upstream", old, "->", tip, "files", len(changes), "build", build, "publish", release)
    if update:
        git("switch", "-c", "candidate")
        git("config", "user.name", "github-actions[bot]")
        git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
        if tip != old:
            merge = subprocess.run(["git", "merge", "--no-ff", "--no-commit", tip])
            require(merge.returncode == 0, "Resolve conflicts: "+git("diff", "--name-only", "--diff-filter=U"))
        current = upstream_version(tip)
        require(version(current) >= version(upstream_version(old)), "Upstream version regressed")
        state["upstream"] = tip
        if release:
            state["version"] = bump(state["version"], current)
        STATE.write_text(json.dumps(state, indent=2)+"\n", encoding="utf8")
        git("add", "--", str(STATE))
        git("commit", "-m", f"Sync {project} {tip[:10]} for CN {state['version']}")
        check_ui(base)
        git("bundle", "create", "candidate.bundle", "refs/heads/candidate", "^"+base)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf8") as f:
        for k,v in dict(build=build,update=update,release=release,sha=git("rev-parse","HEAD"),version=state["version"]).items():
            print(k+"="+str(v).lower(), file=f)


def checkout():
    git("fetch", "--no-tags", "candidate.bundle", "refs/heads/candidate")
    sha = git("rev-parse", "FETCH_HEAD")
    require(sha == os.environ["CANDIDATE"], "Candidate mismatch")
    git("merge-base", "--is-ancestor", os.environ["GITHUB_SHA"], sha)
    git("checkout","--detach",sha)


def prepare():
    path = Path(project,project+".csproj")
    text = path.read_text(encoding="utf-8-sig")
    require("Dalamud.NET.Sdk/" not in text or "Dalamud.NET.Sdk/15." in text, "Review SDK upgrade")
    text, count = re.subn(r"<Version>[0-9.]+</Version>", "<Version>"+state["version"]+"</Version>", text)
    require(count == 1, "Unexpected project version declaration")
    path.write_text(text, encoding="utf8")
    if project == "AutoRetainer":
        descriptor = json.loads(Path(project,project+".json").read_bytes())
        require(descriptor["DalamudApiLevel"] == 15, "Review API change")
    print("Building", package, state["version"], "from", state["upstream"])


def stage():
    # This job consumes only the trusted plan and the tested ZIP as data.
    import hashlib
    from zipfile import ZipFile
    sha = os.environ["CANDIDATE"]
    require(git("rev-parse","HEAD") == os.environ["GITHUB_SHA"], "Unexpected ref")
    git("fetch","--no-tags","candidate.bundle","refs/heads/candidate")
    require(git("rev-parse","FETCH_HEAD") == sha, "Wrong bundle")
    git("merge-base","--is-ancestor",os.environ["GITHUB_SHA"],sha)
    refs = [sha+":"+branch]
    if os.environ["RELEASE"] == "true":
        data = json.loads(git("show", sha+":"+str(STATE)))
        archive = Path("validated/latest.zip")
        with ZipFile(archive) as z:
            manifest = json.loads(z.read(package+".json"))
            require(z.testzip() is None and manifest["InternalName"]==package and manifest["DalamudApiLevel"]==15, "Invalid artifact")
            require(manifest["AssemblyVersion"]==data["version"] and package+".dll" in z.namelist(), "Version mismatch")
        metadata = dict(source=sha, upstream=data["upstream"], version=data["version"], package=package,
                        digest=hashlib.sha256(archive.read_bytes()).hexdigest(), run=os.environ["GITHUB_RUN_ID"])
        print(metadata)
        info = Path("release.json")
        info.write_text(json.dumps(metadata, indent=2)+"\n", encoding="utf8")
        tree = "".join("100644 blob "+git("hash-object","-w",str(p))+"\t"+p.name+"\n" for p in [archive,info])
        oid = subprocess.check_output(["git","mktree"],input=tree,text=True).strip()
        ref = "refs/heads/cn/packages"
        parent = []
        if git("ls-remote","origin",ref):
            git("fetch","--no-tags","origin",ref)
            parent = ["-p",git("rev-parse","FETCH_HEAD")]
            previous = json.loads(git("show","FETCH_HEAD:release.json"))
            require(version(previous["version"]) < version(data["version"]), "Refuse package downgrade")
        commit = git("-c","user.name=github-actions[bot]","-c","user.email=41898282+github-actions[bot]@users.noreply.github.com",
                     "commit-tree",oid,*parent,"-m",f"Stage {package} {data['version']} from {sha[:10]}")
        refs.append(commit+":"+ref)
    git("push","--atomic","origin",*refs)


if __name__ == "__main__":
    {"plan":plan,"checkout":checkout,"prepare":prepare,"stage":stage}[sys.argv[1]]()
