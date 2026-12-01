"""Exercise release staging and recovery without calling either hosting service."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("deployment", Path(__file__).parents[1] / "deploy_pythonanywhere.py")
deployment = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deployment)

REVISION = "a" * 40
REQUIREMENTS = b"Flask>=3.1,<3.2\n"
SOURCE = deployment.HOME + "/SOEN422-FinalProject/web"
OLD_WSGI = f"# existing app\nDATABASE = '{deployment.DATA}/hazards.sqlite3'\n".encode()
FILES = {"requirements.txt": REQUIREMENTS, "server/__init__.py": b"# app"}


class FakeClient:
    def __init__(self, fail_upload=None):
        self.events = []
        self.fail_upload = fail_upload

    def call(self, method, endpoint):
        return json.dumps({"source_directory": SOURCE, "python_version": "3.13",
                           "virtualenv_path": deployment.HOME + "/.virtualenvs/roadwatch"}).encode()

    def read(self, path):
        return OLD_WSGI if path == deployment.WSGI else REQUIREMENTS

    def upload(self, path, content):
        self.events.append(("upload", path, content))
        if path == self.fail_upload:
            self.fail_upload = None
            raise deployment.DeploymentError("Injected uncertain upload")

    def configure(self, source):
        self.events.append(("configure", source))

    def reload(self):
        self.events.append(("reload",))


class DeploymentTests(unittest.TestCase):
    @patch.object(deployment, "verify_live")
    def test_reload_connection_failure_checks_live_revision_before_rollback(self, verify):
        client = FakeClient()
        with patch.object(client, "reload", side_effect=deployment.APIConnectionError("Response lost")):
            deployment.deploy(client, REVISION, FILES)
        verify.assert_called_once_with(REVISION)
        self.assertEqual(client.events[-1], ("configure", f"{deployment.HOME}/roadwatch-releases/{REVISION}/web"))

    @patch.object(deployment, "verify_live")
    def test_stages_complete_release_before_switch_and_preserves_database(self, verify):
        client = FakeClient()
        deployment.deploy(client, REVISION, FILES)
        release = f"{deployment.HOME}/roadwatch-releases/{REVISION}/web"
        uploads = [e for e in client.events if e[0] == "upload"]
        self.assertEqual([e[1] for e in uploads[:2]], [release + "/" + n for n in FILES])
        self.assertEqual(uploads[-1][1], deployment.WSGI)
        self.assertIn(f'{deployment.DATA}/hazards.sqlite3'.encode(), uploads[-1][2])
        self.assertNotIn(deployment.DATA + "/hazards.sqlite3", [e[1] for e in uploads])
        self.assertEqual(client.events[-2:], [("configure", release), ("reload",)])
        verify.assert_called_once_with(REVISION)

    @patch.object(deployment, "verify_live")
    def test_partial_staging_failure_does_not_switch_running_app(self, verify):
        release = f"{deployment.HOME}/roadwatch-releases/{REVISION}/web"
        client = FakeClient(fail_upload=release + "/server/__init__.py")
        with self.assertRaises(deployment.DeploymentError):
            deployment.deploy(client, REVISION, FILES)
        self.assertFalse(any(e[0] in {"configure", "reload"} or e[1] == deployment.WSGI for e in client.events))
        verify.assert_not_called()

    @patch.object(deployment, "verify_live", side_effect=deployment.DeploymentError("Unhealthy release"))
    def test_failed_smoke_check_restores_previous_application(self, verify):
        client = FakeClient()
        with self.assertRaisesRegex(deployment.DeploymentError, "Unhealthy"):
            deployment.deploy(client, REVISION, FILES)
        self.assertEqual(client.events[-3:], [("upload", deployment.WSGI, OLD_WSGI),
                                            ("configure", SOURCE), ("reload",)])

    @patch.object(deployment, "verify_live")
    def test_uncertain_wsgi_write_also_rolls_back(self, verify):
        client = FakeClient(fail_upload=deployment.WSGI)
        with self.assertRaises(deployment.DeploymentError):
            deployment.deploy(client, REVISION, FILES)
        self.assertEqual(client.events[-3:], [("upload", deployment.WSGI, OLD_WSGI),
                                            ("configure", SOURCE), ("reload",)])
        verify.assert_not_called()

    def test_changed_dependencies_block_before_upload(self):
        client = FakeClient()
        with self.assertRaisesRegex(deployment.DeploymentError, "Requirements changed"):
            deployment.deploy(client, REVISION, {**FILES, "requirements.txt": b"new dependency\n"})
        self.assertEqual(client.events, [])

    def test_symlinks_and_database_files_are_not_uploaded(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "web/server").mkdir(parents=True)
            (root / "web/server/link.py").symlink_to("/etc/passwd")
            for name in ("web/server/link.py", "web/server/data.sqlite3", "web/server/.env"):
                with self.subTest(name=name), patch.object(deployment, "ROOT", root), \
                        patch.object(deployment.subprocess, "check_output", return_value=(name + "\0").encode()):
                    with self.assertRaises(deployment.DeploymentError):
                        deployment.source_files()

    def test_missing_token_is_actionable(self):
        with self.assertRaisesRegex(deployment.DeploymentError, "repository secret"):
            deployment.APIClient("")

    def test_wsgi_stamps_revision_and_uses_shared_database(self):
        source = deployment.wsgi_source(SOURCE, REVISION)
        compile(source, "managed_wsgi.py", "exec")
        self.assertIn(b'X-Roadwatch-Revision', source)
        self.assertIn(REVISION.encode(), source)
        self.assertIn((deployment.DATA + "/hazards.sqlite3").encode(), source)


if __name__ == "__main__":
    unittest.main()
