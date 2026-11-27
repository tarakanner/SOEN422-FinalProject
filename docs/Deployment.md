# PythonAnywhere deployment

Account: `RoadwatchProject` (US service). Source checkout:
`/home/RoadwatchProject/SOEN422-FinalProject`.

Live site: <https://roadwatchproject.pythonanywhere.com/>.
The active automated release identifies its commit in the `X-Roadwatch-Revision`
response header. Before automation, deployments used the Git checkout below.

One Flask application serves both the page and API. Use Python 3.13 and the
virtualenv `/home/RoadwatchProject/.virtualenvs/roadwatch`. The database is
`/home/RoadwatchProject/roadwatch-data/hazards.sqlite3`, outside the Git checkout.

## Initial setup

Clone the private repository in a PythonAnywhere Bash console. Authenticate with
your GitHub collaborator username and a personal access token at the password
prompt. Never put the token in a URL, script, or tracked file.

```sh
git clone https://github.com/tarakanner/SOEN422-FinalProject.git
cd ~/SOEN422-FinalProject
python3.13 -m venv ~/.virtualenvs/roadwatch
~/.virtualenvs/roadwatch/bin/pip install -r web/requirements.txt
cd web
~/.virtualenvs/roadwatch/bin/python -m unittest discover -s tests -v
mkdir -p ~/roadwatch-data
```

In the Web tab, add an app using **Manual configuration → Python 3.13**.
Set the virtualenv path above. Replace the provider's WSGI file with:

```python
import os
import sys

sys.path.insert(0, '/home/RoadwatchProject/SOEN422-FinalProject/web')
os.environ['DATABASE_PATH'] = '/home/RoadwatchProject/roadwatch-data/hazards.sqlite3'

from server import create_app
application = create_app()
```

Enable **Force HTTPS**, then reload. Flask serves `/static/`; no separate
frontend deployment or development server is needed. Keep one app instance:
application initialization clears the shared phone/manual position, while
retaining incident history.

## Automatic deployment (GitHub Actions)

Workflow: `.github/workflows/deploy-web.yml`.

- Pull requests affecting `web/` run the application and deployment tests.
- Pushes/merges to `main` affecting `web/` automatically test and deploy.
  Changes outside `web/` (including firmware, docs, and deployment scripts)
  do not start an automatic run. Use the manual button to validate changes
  to the workflow/deployment scripts themselves.
- The **Run workflow** button in GitHub Actions supports a manual run on `main`.
- `PYTHONANYWHERE_API_TOKEN` must exist as a GitHub repository Actions secret.
  Obtain it from PythonAnywhere **Account → API token**, then save it at
  **GitHub Settings → Secrets and variables → Actions**. Never put it in Git or chat.
  The token grants hosting-account API access to workflows in this repository.

The script `scripts/deploy_pythonanywhere.py` uses the provider's HTTPS file and
reload APIs (no paid SSH feature). It uploads only tracked `web/server/` files
and `web/requirements.txt` into:

```text
/home/RoadwatchProject/roadwatch-releases/<commit-sha>/web
```

After all uploads succeed, it saves the previous WSGI to
`/home/RoadwatchProject/roadwatch-data/previous_wsgi.py`, switches WSGI and the
Web-tab source-directory setting to the release, and reloads. It confirms that
both the page and API serve the expected commit. If activation fails, it attempts
to restore the previous WSGI/source configuration and reload again. The running
app is untouched if staging fails. Uploads respect the API's 40 calls/minute limit.
Deployments are serialized; superseded main revisions are skipped before upload.
SQLite stays at the existing persistent path and is never uploaded or replaced.
Each successful reload requires a new phone fix/manual selection, as before.

**No manual `git pull` or Web-tab reload is needed after a successful run.** The
Git checkout remains available for maintenance, but the live app uses its active
release directory. Updating that checkout alone no longer updates the website.
To check deployment, open the latest GitHub Actions run and look for both jobs
passing. A missing secret or changed Python dependencies causes an explicit failure.

### Changing dependencies

The deployment uses the existing hosted virtualenv. It stops before uploading if
`requirements.txt` differs from the active release. For a deliberate dependency
change, first test it in CI, then in the hosting Bash console install the new
requirements from the Git checkout:

```sh
cd ~/SOEN422-FinalProject
git pull --ff-only origin main
~/.virtualenvs/roadwatch/bin/pip install -r web/requirements.txt
```

After successful installation, copy that requirements file to the active source
path shown in the Web tab (replace `<active-source>` below with that exact path):

```sh
cp ~/SOEN422-FinalProject/web/requirements.txt <active-source>/requirements.txt
```

Rerun the failed workflow. Installing dependencies changes the shared virtualenv;
keep the previous requirements available in case those changes need reverting.
Do not mark the requirements as installed if pip failed.

### Manual fallback before automation is activated

```sh
cd ~/SOEN422-FinalProject
git pull --ff-only origin main
~/.virtualenvs/roadwatch/bin/pip install -r web/requirements.txt
cd web
~/.virtualenvs/roadwatch/bin/python -m unittest discover -s tests -v
```

Then click **Web → Reload**. This fallback applies while WSGI still imports the
Git checkout. After automation is active, use the Actions workflow instead.

Before future schema-changing releases, back up SQLite with its backup API.
Source rollback does not undo database migrations. The impact-time positioning
upgrade automatically saves `<database>.before-impact-time.sqlite3` using SQLite
backup before additive schema changes. Keep this snapshot outside the source
release directory with the persistent database; existing incidents are preserved.

## Verification and rollback

Verify HTTPS page/assets and JSON state; manual incident creation and colour
changes; shared counts in two clients; nearby queries; reset of disposable test
data; and history persistence after a Web-tab reload. Check real phone location
permissions/sharing on the phone and TTGO hotspot requests when hardware exists.
Do not start laptop location sharing on behalf of the phone.

If automatic recovery fails, use PythonAnywhere's file editor to copy
`/home/RoadwatchProject/roadwatch-data/previous_wsgi.py` back to
`/var/www/roadwatchproject_pythonanywhere_com_wsgi.py`, then click **Web → Reload**.
Restore the Web-tab source-directory setting to the source path inside that WSGI.
For an older release, set WSGI's `sys.path` entry and Web-tab source directory to
that release's `web/` directory and reload. Keep the persistent DATABASE_PATH.
Do not delete an active or recovery release. Old inactive release directories can
be removed later through the file manager if storage is needed.

The app currently has shared public demo access, including location/state reads,
incident writes, and reset. Use test coordinates until access control is added.

Free web apps expire after one month. Use the Web tab's renewal button before
the displayed expiry date. Review error/server/access logs there if requests fail.

## Initial deployment verification

- All 15 API tests passed on PythonAnywhere with Python 3.13.
- HTTPS page, JavaScript, CSS, state, and nearby API returned 200; HTTP redirected
  to HTTPS. Individual requests from the deployer's machine took 0.09–0.18 s
  in a small sequential smoke check, not a load benchmark.
- Manual test coordinates and three mock reports created one area, transitioning
  from yellow to orange. These three sample incidents remain on the site.
- A Web-tab app reload retained all three incidents and required a new location,
  as designed. Safari and Chrome displayed the same counts; Chrome rendered the
  street tiles and area overlay. Safari's street background remained blank in
  this session; its cause was not established.
- HTTPS is forced. The Web tab initially displayed an expiry of December 20, 2026.
- Live reset, real phone GPS sharing, sustained polling/load, and TTGO hotspot
  access still require verification. Reset and concurrent writes passed the
  isolated API test suite; live smoke checks did not exercise hardware.

References: [Flask setup](https://help.pythonanywhere.com/pages/Flask/),
[Force HTTPS](https://help.pythonanywhere.com/pages/ForcingHTTPS/),
[free account limits](https://help.pythonanywhere.com/pages/FreeAccountsFeatures/),
[hosting API](https://help.pythonanywhere.com/pages/API/).
