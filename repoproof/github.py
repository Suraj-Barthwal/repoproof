"""Ingest: read a public GitHub repository over HTTPS. Repository code is never executed."""
import re
import tarfile
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, field
from urllib.parse import quote

import httpx

from . import config

URL_RE = re.compile(
    r"^https?://(?:www\.)?github\.com/([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9._-]{1,100})(?:[/?#].*)?$")
TEXT_EXT = set(".py .js .jsx .ts .tsx .mjs .cjs .go .rs .java .kt .rb .php .c .h .cc .cpp .hpp .cs .swift "
               ".scala .sh .ps1 .sql .html .css .scss .vue .svelte .json .toml .yaml .yml .ini .cfg .xml "
               ".gradle .tf .proto .graphql .ipynb .dart .lua .r .ex .exs .md .txt".split())
TEXT_NAMES = {"dockerfile", "makefile", "procfile", "gemfile", ".env.example", "license"}
MANIFESTS = {"package.json", "requirements.txt", "pyproject.toml", "go.mod", "cargo.toml", "dockerfile",
             "docker-compose.yml", "render.yaml", "pom.xml", "build.gradle", "gemfile", "composer.json"}
NOISE_DIRS = {"node_modules", "vendor", "dist", "build", ".venv", "venv", "__pycache__", "third_party"}
LOCKFILES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "cargo.lock", "composer.lock"}
MAX_ARCHIVE_BYTES = 40_000_000
MAX_UNPACKED_BYTES = 400_000_000
LOW_VALUE = {"test", "tests", "__tests__", "spec", "examples", "example", "docs", "fixtures", "sample_repo"}


class IngestError(Exception):
    """A problem the user can understand and act on."""


class RateLimited(IngestError):
    """GitHub's API quota is used up. Shared hosts often start in this state."""


@dataclass
class Repo:
    name: str
    sha: str
    branch: str = ""
    files: dict[str, str] = field(default_factory=dict)
    readme_path: str = ""
    readme: str = ""
    skipped: list[dict] = field(default_factory=list)


def parse_url(url: str) -> tuple[str, str]:
    match = URL_RE.match(url.strip())
    if not match:
        raise IngestError("Enter a public repository URL like https://github.com/owner/repo")
    owner, name = match.group(1), match.group(2).removesuffix(".git")
    if name in {"", ".", ".."}:
        raise IngestError("That repository name is not valid.")
    return owner, name


def _client() -> httpx.Client:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "repoproof"}
    if config.GITHUB_TOKEN:
        headers["Authorization"] = f"Bearer {config.GITHUB_TOKEN}"
    return httpx.Client(base_url="https://api.github.com", headers=headers, timeout=20, follow_redirects=True)


def _api(client: httpx.Client, path: str) -> dict:
    try:
        r = client.get(path)
    except httpx.HTTPError as exc:
        raise IngestError("GitHub could not be reached. Try again in a minute.") from exc
    if r.status_code == 404:
        raise IngestError("Repository not found. It may be private or misspelled.")
    if r.status_code in (403, 429):
        raise RateLimited("GitHub's API rate limit was reached. Try again later or set GITHUB_TOKEN.")
    if r.status_code == 409:
        raise IngestError("This repository is empty.")
    if r.status_code >= 400:
        raise IngestError(f"GitHub returned an error ({r.status_code}).")
    return r.json()


def resolve(url: str, client: httpx.Client | None = None) -> Repo:
    """Pin the audit to one commit so evidence links never drift."""
    owner, name = parse_url(url)
    with client or _client() as c:
        try:
            meta = _api(c, f"/repos/{owner}/{name}")
            branch = meta["default_branch"]
            commit = _api(c, f"/repos/{owner}/{name}/commits/{quote(branch, safe='')}")
        except RateLimited:
            return _resolve_without_api(c, owner, name)
    return Repo(name=meta["full_name"], sha=commit["sha"], branch=branch)


# ---- Fallback used when the API quota is gone: the same public routes as "git clone" and
# "Download ZIP". They need no token. The API token is never sent to these hosts.

def _public(c: httpx.Client, url: str) -> httpx.Request:
    """A request without the API token. An empty header is not enough: github.com answers 401."""
    request = c.build_request("GET", url, headers={"Accept": "*/*"})
    request.headers.pop("Authorization", None)
    return request


def _resolve_without_api(c: httpx.Client, owner: str, name: str) -> Repo:
    try:
        r = c.send(_public(c, f"https://github.com/{owner}/{name}.git/info/refs?service=git-upload-pack"),
                   follow_redirects=True)
    except httpx.HTTPError as exc:
        raise IngestError("GitHub could not be reached. Try again in a minute.") from exc
    if r.status_code in (401, 404):
        raise IngestError("Repository not found. It may be private or misspelled.")
    if r.status_code != 200:
        raise RateLimited("GitHub is limiting requests right now. Try again in a minute.")
    head = re.search(r"([0-9a-f]{40}) HEAD\0", r.text)
    if not head:
        raise IngestError("This repository is empty.")
    branch = re.search(r"symref=HEAD:refs/heads/(\S+)", r.text)
    return Repo(name=f"{owner}/{name}", sha=head.group(1), branch=branch.group(1) if branch else "")


def _ingest_archive(c: httpx.Client, repo: Repo) -> None:
    """Read files from the commit's archive in memory. Nothing is unpacked to disk."""
    with tempfile.SpooledTemporaryFile(max_size=5_000_000) as archive:
        try:
            url = f"https://codeload.github.com/{repo.name}/tar.gz/{repo.sha}"
            with closing(c.send(_public(c, url), stream=True, follow_redirects=True)) as r:
                if r.status_code != 200:
                    raise RateLimited("GitHub is limiting requests right now. Try again in a minute.")
                size = 0
                for part in r.iter_bytes():
                    size += len(part)
                    if size > MAX_ARCHIVE_BYTES:
                        raise IngestError("This repository is too large to audit here.")
                    archive.write(part)
        except httpx.HTTPError as exc:
            raise IngestError("The download from GitHub failed. Try again in a minute.") from exc
        archive.seek(0)
        members, unpacked = {}, 0
        with tarfile.open(fileobj=archive, mode="r:gz") as tar:
            for m in tar:
                unpacked += m.size
                if unpacked > MAX_UNPACKED_BYTES:
                    raise IngestError("This repository is too large to audit here.")
                if m.isfile() and "/" in m.name:
                    members[m.name.split("/", 1)[1]] = m    # drop the "repo-sha/" folder
            paths, repo.skipped = select([(p, m.size) for p, m in members.items()])
            for path in paths:
                repo.files[path] = tar.extractfile(members[path]).read().decode("utf-8", errors="replace")


def _is_readme(path: str) -> bool:
    return "/" not in path and path.lower().split(".")[0] == "readme"


def _is_text(path: str) -> bool:
    name = path.rsplit("/", 1)[-1].lower()
    return name in TEXT_NAMES or any(name.endswith(ext) for ext in TEXT_EXT)


def _priority(path: str) -> tuple:
    parts = path.lower().split("/")
    if _is_readme(path):
        rank = 0
    elif parts[-1] in MANIFESTS:
        rank = 1
    elif parts[-1].endswith((".md", ".txt")):
        rank = 5
    elif set(parts[:-1]) & LOW_VALUE:
        rank = 4
    elif parts[-1].endswith((".json", ".css", ".xml")):
        rank = 3
    else:
        rank = 2
    return rank, len(parts), path


def select(entries: list[tuple[str, int]]) -> tuple[list[str], list[dict]]:
    """Choose which files to read. Everything readable but left out is reported."""
    picked, skipped = [], []
    for path, size in sorted(entries, key=lambda e: _priority(e[0])):
        parts = path.lower().split("/")
        if set(parts[:-1]) & NOISE_DIRS or parts[-1] in LOCKFILES or not _is_text(path):
            continue  # dependencies, lockfiles and binaries are not source evidence
        if size > config.MAX_FILE_BYTES:
            skipped.append({"path": path, "reason": f"larger than {config.MAX_FILE_BYTES // 1000} KB"})
        elif len(picked) >= config.MAX_FILES:
            skipped.append({"path": path, "reason": f"over the {config.MAX_FILES}-file limit"})
        else:
            picked.append(path)
    return picked, skipped


def _finish(repo: Repo) -> Repo:
    readmes = [p for p in repo.files if _is_readme(p)]
    if not readmes:
        raise IngestError("No README was found in the repository root, so there are no claims to audit.")
    repo.readme_path = min(readmes, key=lambda p: (not p.lower().endswith(".md"), p))
    repo.readme = repo.files[repo.readme_path]
    return repo


def ingest(repo: Repo, client: httpx.Client | None = None) -> Repo:
    with client or _client() as c:
        try:
            tree = _api(c, f"/repos/{repo.name}/git/trees/{repo.sha}?recursive=1")
        except RateLimited:
            _ingest_archive(c, repo)
            return _finish(repo)
        entries = [(t["path"], t.get("size", 0)) for t in tree["tree"] if t["type"] == "blob"]
        paths, repo.skipped = select(entries)
        if tree.get("truncated"):
            repo.skipped.append({"path": "(more files)", "reason": "GitHub truncated the file list"})

        def fetch(path: str) -> tuple[str, str | None]:
            url = f"https://raw.githubusercontent.com/{repo.name}/{repo.sha}/{quote(path)}"
            for _ in range(2):
                try:
                    # A bare request: the API token is never sent to the raw host.
                    r = c.send(_public(c, url))
                    if r.status_code == 200:
                        return path, r.content[:config.MAX_FILE_BYTES].decode("utf-8", errors="replace")
                except httpx.HTTPError:
                    pass
            return path, None

        with ThreadPoolExecutor(8) as pool:
            for path, text in pool.map(fetch, paths):
                if text is None:
                    repo.skipped.append({"path": path, "reason": "download failed"})
                else:
                    repo.files[path] = text
    return _finish(repo)


def ingest_sample() -> Repo:
    """The bundled test repository, read from disk. Its README contains deliberate lies."""
    repo = Repo(name="sample/tinytasks", sha="bundled")
    for path in sorted(config.SAMPLE_REPO.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            repo.files[path.relative_to(config.SAMPLE_REPO).as_posix()] = path.read_text("utf-8")
    return _finish(repo)
