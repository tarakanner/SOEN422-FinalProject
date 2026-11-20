# PythonAnywhere deployment

Account: `RoadwatchProject` (US service). Source checkout:
`/home/RoadwatchProject/SOEN422-FinalProject`.

Live site: <https://roadwatchproject.pythonanywhere.com/>.
Deployed application revision: `05485817bd2e0a9d453e88782743b1c74b243c93`.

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

## Updating after a GitHub push

Push local changes to GitHub first. Then run in the hosting Bash console:

```sh
cd ~/SOEN422-FinalProject
git status --short
git rev-parse HEAD  # Record this for rollback.
git pull --ff-only origin main
~/.virtualenvs/roadwatch/bin/pip install -r web/requirements.txt
cd web
~/.virtualenvs/roadwatch/bin/python -m unittest discover -s tests -v
```

If the checkout has unexpected edits or tests fail, resolve them before reloading.
Git may request your username and token again. This is a manual pull/reload
workflow; pushing to GitHub alone does not deploy. In the Web tab, click Reload
and check `/` and `/api/state`. After reload, select a new test location or
capture a new phone fix.

Before any future schema-changing release, back up the database using SQLite's
backup API. Never replace the hosted database with a local test database.

## Verification and rollback

Verify HTTPS page/assets and JSON state; manual incident creation and colour
changes; shared counts in two clients; nearby queries; reset of disposable test
data; and history persistence after a Web-tab reload. Check real phone location
permissions/sharing on the phone and TTGO hotspot requests when hardware exists.
Do not start laptop location sharing on behalf of the phone.

If the website or API breaks, use the previous recorded commit with
`git switch --detach <previous-commit>`, reinstall its requirements, and reload.
Return to `main` before the next update. Source rollback does not undo database
schema changes; those need a compatible migration or a database backup.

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
[free account limits](https://help.pythonanywhere.com/pages/FreeAccountsFeatures/).
