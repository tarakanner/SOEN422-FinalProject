"""Deploy tracked Flask source via the PythonAnywhere API; no SSH or extra packages.

Uploads a complete release before switching WSGI, preserves SQLite, and restores
previous WSGI/config if activation fails. Run by the main-branch Actions workflow.
"""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
import uuid

ACCOUNT = "RoadwatchProject"
DOMAIN = "roadwatchproject.pythonanywhere.com"
HOME = f"/home/{ACCOUNT}"
DATA = f"{HOME}/roadwatch-data"
WSGI = "/var/www/roadwatchproject_pythonanywhere_com_wsgi.py"
API = f"https://www.pythonanywhere.com/api/v0/user/{ACCOUNT}"
REPOSITORY = "tarakanner/SOEN422-FinalProject"
ROOT = Path(__file__).resolve().parents[1]


class DeploymentError(Exception):
    pass


class APIConnectionError(DeploymentError):
    pass


class APIClient:
    def __init__(self, token):
        if not token:
            raise DeploymentError("Add the PYTHONANYWHERE_API_TOKEN repository secret first.")
        self.token = token
        self.last_request = 0

    def call(self, method, endpoint, data=None, content_type=None):
        # Provider limit is 40 calls/minute. This also spaces file uploads.
        time.sleep(max(0, 1.6 - (time.monotonic() - self.last_request)))
        self.last_request = time.monotonic()
        headers = {"Authorization": f"Token {self.token}"}
        if content_type:
            headers["Content-Type"] = content_type
        try:
            with urlopen(Request(API + endpoint, data=data, headers=headers, method=method), timeout=60) as response:
                return response.read()
        except HTTPError as error:
            # Do not print response bodies, headers, or credentials.
            raise DeploymentError(f"PythonAnywhere {method} {endpoint}: HTTP {error.code}.") from None
        except (URLError, TimeoutError):
            raise APIConnectionError(f"PythonAnywhere {method} {endpoint}: connection failed.") from None

    def read(self, path):
        return self.call("GET", "/files/path" + quote(path, safe="/"))

    def upload(self, path, content):
        boundary = uuid.uuid4().hex
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="content"; filename="upload"\r\n'
                'Content-Type: application/octet-stream\r\n\r\n').encode() + content + f"\r\n--{boundary}--\r\n".encode()
        self.call("POST", "/files/path" + quote(path, safe="/"), body, f"multipart/form-data; boundary={boundary}")

    def configure(self, source):
        self.call("PATCH", f"/webapps/{DOMAIN}/", json.dumps({"source_directory": source}).encode(), "application/json")

    def reload(self):
        self.call("POST", f"/webapps/{DOMAIN}/reload/", b"")


def source_files():
    names = subprocess.check_output(
        ["git", "ls-files", "-z", "--", "web/server", "web/requirements.txt"], cwd=ROOT
    ).decode().split("\0")
    files = {}
    for name in filter(None, names):
        path = Path(name)
        if any(part.startswith(".") or part in {"instance", "__pycache__"} for part in path.parts):
            raise DeploymentError(f"Refusing unexpected deployment path: {name}")
        if path.suffix in {".sqlite3", ".sqlite", ".db", ".pyc", ".pem", ".key"}:
            raise DeploymentError(f"Refusing runtime or credential file: {name}")
        full = ROOT / path
        if full.is_symlink() or not full.is_file():
            raise DeploymentError(f"Deployment file must be a regular file: {name}")
        files[path.relative_to("web").as_posix()] = full.read_bytes()
    if not {"server/__init__.py", "server/schema.sql", "server/templates/index.html", "requirements.txt"} <= files.keys():
        raise DeploymentError("Required Flask source is missing.")
    return files


def wsgi_source(source, revision):
    return f'''# Managed by .github/workflows/deploy-web.yml
import os
import sys
sys.path.insert(0, {source!r})
os.environ["DATABASE_PATH"] = {DATA + "/hazards.sqlite3"!r}
from server import create_app
_app = create_app()

def application(environ, start_response):
    def with_revision(status, headers, exc_info=None):
        headers.append(("X-Roadwatch-Revision", {revision!r}))
        return start_response(status, headers, exc_info)
    return _app(environ, with_revision)
'''.encode()


def verify_live(revision, attempts=20):
    for attempt in range(attempts):
        try:
            for path in ("/", "/api/state"):
                request = Request(f"https://{DOMAIN}{path}", headers={"Cache-Control": "no-cache"})
                with urlopen(request, timeout=15) as response:
                    if response.status != 200 or response.headers.get("X-Roadwatch-Revision") != revision:
                        raise ValueError("Old or unhealthy release")
                    content = response.read()
                    if path == "/api/state":
                        state = json.loads(content)
                        if not {"device", "areas", "totals"} <= state.keys():
                            raise ValueError("Unexpected state")
            return
        except (URLError, TimeoutError, ValueError):
            if attempt + 1 < attempts:
                time.sleep(3)
    raise DeploymentError("Live page/API did not confirm the new revision after reload.")


def deploy(client, revision, files):
    config = json.loads(client.call("GET", f"/webapps/{DOMAIN}/"))
    old_source = config.get("source_directory", "").rstrip("/")
    if not old_source.startswith(HOME + "/") or config.get("python_version") != "3.13":
        raise DeploymentError("Unexpected PythonAnywhere source path or Python version; inspect Web settings.")
    if config.get("virtualenv_path", "").rstrip("/") != HOME + "/.virtualenvs/roadwatch":
        raise DeploymentError("Unexpected virtualenv; inspect Web settings before deploying.")
    if client.read(old_source + "/requirements.txt") != files["requirements.txt"]:
        raise DeploymentError(
            "Requirements changed. Install web/requirements.txt in the hosted roadwatch virtualenv, "
            "update the active source's requirements.txt to match, then rerun this workflow. See docs/Deployment.md."
        )
    previous_wsgi = client.read(WSGI)
    if (DATA + "/hazards.sqlite3").encode() not in previous_wsgi:
        raise DeploymentError("WSGI does not use the expected persistent database; refusing to switch it.")
    source = f"{HOME}/roadwatch-releases/{revision}/web"
    for name, content in files.items():
        client.upload(source + "/" + name, content)
        print(f"Uploaded {name}")
    # A stable recovery copy lives outside the release/source tree.
    client.upload(DATA + "/previous_wsgi.py", previous_wsgi)
    switched = False
    try:
        # Mark before the request: an uncertain upload result also needs recovery.
        switched = True
        client.upload(WSGI, wsgi_source(source, revision))
        client.configure(source)
        try:
            client.reload()
        except APIConnectionError:
            print("Reload response unavailable. Checking whether the new revision went live.")
        verify_live(revision)
    except Exception:
        if switched:
            try:
                client.upload(WSGI, previous_wsgi)
                client.configure(old_source)
                client.reload()
                print("Activation failed; restored the previous WSGI and source configuration.", file=sys.stderr)
            except Exception:
                print(f"Automatic rollback failed. Restore {DATA}/previous_wsgi.py to {WSGI} and reload via Web tab.", file=sys.stderr)
        raise
    print(f"Deployed {revision}: https://{DOMAIN}")


def main():
    revision = os.environ.get("GITHUB_SHA", "")
    if not re.fullmatch(r"[0-9a-f]{40}", revision) or os.environ.get("GITHUB_REF") != "refs/heads/main":
        raise DeploymentError("Deployment must run from main with a full commit SHA.")
    if subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip() != revision:
        raise DeploymentError("Checkout does not match the tested workflow revision.")
    github_token = os.environ.get("GH_TOKEN", "")
    if not github_token:
        raise DeploymentError("Missing workflow GitHub token for superseded-run check.")
    request = Request(f"https://api.github.com/repos/{REPOSITORY}/commits/main", headers={
        "Authorization": f"Bearer {github_token}", "Accept": "application/vnd.github+json"
    })
    with urlopen(request, timeout=30) as response:
        latest = json.load(response)["sha"]
    if latest != revision:
        print("Skipping superseded revision; a newer main commit exists.")
        return
    deploy(APIClient(os.environ.get("PYTHONANYWHERE_API_TOKEN", "")), revision, source_files())


if __name__ == "__main__":
    try:
        main()
    except (DeploymentError, HTTPError, URLError, TimeoutError) as error:
        print(f"Deployment failed: {error}", file=sys.stderr)
        sys.exit(1)
