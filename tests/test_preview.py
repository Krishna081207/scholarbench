import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import httpx

from ops import preview


class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.deployment = dict(id="live", target="production", readyState="READY", projectId="p")
        self.project = dict(
            name="scholarbench", id="p", ssoProtection={"deploymentType": "all"},
            targets={"production": {"id": "live", "alias": []}},
            env=[dict(key="PYTHON_API_URL", target=["production"])],
        )
        self.url = "https://test-instance.trycloudflare.com"
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        patcher = patch.object(preview, "PREVIEW", self.directory)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_domain_lookup_checks_live_id_and_project_even_with_empty_aliases(self):
        self.assertEqual(preview.production_source(self.project, self.deployment, "p"), "live")
        for changed in [dict(id="old"), dict(projectId="wrong"), dict(target="preview")]:
            with self.assertRaises(RuntimeError):
                preview.production_source(self.project, self.deployment | changed, "p")

    def test_rejects_unprotected_or_shared_configuration(self):
        for changed in [dict(ssoProtection={"deploymentType": "preview"}),
                        dict(env=[dict(key="PYTHON_API_URL", target=["production", "preview"])])]:
            with self.assertRaises(RuntimeError):
                preview.production_source(self.project | changed, self.deployment, "p")

    def test_never_follows_redirect_or_sends_credentials_on_first_probe(self):
        def respond(request):
            self.assertNotIn("CF-Access-Client-Secret", request.headers)
            return httpx.Response(302, headers={"Location": "https://invalid.example/"})

        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            with self.assertRaises(RuntimeError):
                preview.confirm_tunnel(client, self.url, "test")

    def test_running_service_is_reused(self):
        with patch.object(preview, "start") as start, patch.object(preview, "ready", return_value=True):
            preview.ensure_service(None, None, "rust", [], None, {}, "http://127.0.0.1:8081", 200)
            start.assert_not_called()

    def test_domain_verification_retry_does_not_rebuild_twice(self):
        linked = self.directory / ".vercel"
        linked.mkdir()
        (linked / "project.json").write_text('{"projectId":"p"}')
        project = json.dumps(self.project)
        old = json.dumps(self.deployment)
        new = json.dumps(self.deployment | dict(id="new"))
        responses = [project, old, b"", b"", old, project, old, new]
        with patch.object(preview, "FRONTEND", self.directory), \
                patch.object(preview, "vercel", side_effect=responses) as cli:
            with self.assertRaises(RuntimeError):
                preview.publish({"projectId": "p"}, self.url)
            self.assertFalse((self.directory / "tunnel.url").exists())
            preview.publish({"projectId": "p"}, self.url)
            writes = [c.args[1] for c in cli.call_args_list if c.args[1] != "api"]
            self.assertEqual(writes, ["env", "redeploy"])
            self.assertEqual((self.directory / "tunnel.url").read_text(), self.url)

    def test_existing_tunnel_needs_no_redeploy(self):
        (self.directory / "tunnel.url").write_text(self.url)
        (self.directory / "tunnel.log").write_text(self.url + "\nRegistered tunnel connection")
        (self.directory / "tunnel-process.json").write_text(json.dumps(dict(pid=1, log="tunnel.log")))
        monitor = preview.Tunnel({}, self.directory)
        with patch.object(preview, "active_tunnel", return_value=True), \
                patch.object(preview, "ready", return_value=True), \
                patch.object(preview, "publish") as deploy:
            monitor.ensure(Mock(), "test")
            self.assertTrue(monitor.verified)
            deploy.assert_not_called()

    def test_tunnel_exit_recovers_with_backoff_and_one_rebuild(self):
        monitor = preview.Tunnel({"cloudflared": "cloudflared"}, self.directory)
        monitor.process = Mock()
        monitor.process.poll.return_value = 1
        child = Mock(pid=2)
        child.poll.return_value = None
        with patch.object(preview, "start", return_value=child) as start, \
                patch.object(preview.httpx, "Client") as client, \
                patch.object(preview, "confirm_tunnel") as verify, \
                patch.object(preview, "publish", side_effect=[RuntimeError(), None]) as deploy:
            client.return_value.__enter__.return_value.get.return_value = Mock(
                status_code=200, cookies={"scholar_session": "test"}
            )
            with patch.object(Path, "read_text", return_value=self.url + "\nRegistered tunnel connection"):
                with self.assertRaises(RuntimeError):
                    monitor.ensure(Mock(), "test")
                monitor.ensure(Mock(), "test")
                self.assertEqual(deploy.call_count, 1)
                monitor.retry_at = 0
                monitor.ensure(Mock(), "test")
                monitor.ensure(Mock(), "test")
                self.assertEqual(deploy.call_count, 2)
                self.assertEqual(verify.call_count, 2)
                start.assert_called_once()
                self.assertTrue(monitor.verified)
