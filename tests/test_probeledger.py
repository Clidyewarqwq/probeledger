import json
import socket
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from probeledger.alerts import AlertEngine, payload_for
from probeledger.conditions import json_path_get
from probeledger.config import parse_config
from probeledger.models import Config, Endpoint, MaintenanceWindow, ProbeResult, Webhook
from probeledger.probes import probe
from probeledger.report import html_status, prometheus, text_report
from probeledger.slo import availability, burn_rate, percentile, slo_report
from probeledger.store import Store


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health":
            body = json.dumps({"status": "ok", "data": {"items": [{"id": 7}]}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("X-Env", "prod")
        elif self.path == "/degraded":
            body = b'{"status": "degraded"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
        else:
            body = b"not found"
            self.send_response(404)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def result(name="api", ok=True, ts=None, latency=10.0, maintenance=False):
    return ProbeResult(name, time.time() if ts is None else ts, ok, latency,
                       200 if ok else 500, "", {}, {}, maintenance)


class JsonPathTest(unittest.TestCase):
    def test_nested_and_index(self):
        doc = {"data": {"items": [{"id": 7}]}}
        self.assertEqual(json_path_get(doc, "$.data.items[0].id"), (True, 7))

    def test_missing(self):
        self.assertEqual(json_path_get({"a": 1}, "$.b"), (False, None))
        self.assertEqual(json_path_get({"a": [1]}, "$.a[5]"), (False, None))

    def test_bad_syntax(self):
        with self.assertRaises(ValueError):
            json_path_get({}, "status")
        with self.assertRaises(ValueError):
            json_path_get({}, "$..a")


class ConfigTest(unittest.TestCase):
    def test_parse_full(self):
        cfg = parse_config({
            "db_path": "x.db",
            "endpoints": [{"name": "api", "url": "https://example.com/health",
                           "json_path": "$.status", "json_equals": "ok",
                           "slo_target": 0.999}],
            "webhooks": [{"name": "ops", "url": "https://hooks.example.com/x",
                          "style": "slack"}],
            "maintenance": [{"name": "deploy", "start": "2027-01-01T00:00:00Z",
                             "end": "2027-01-01T01:00:00Z", "endpoints": ["api"]}],
        })
        self.assertEqual(cfg.endpoints[0].json_equals, "ok")
        self.assertTrue(cfg.endpoints[0].json_equals_set)
        self.assertEqual(len(cfg.webhooks), 1)

    def test_unknown_key_rejected(self):
        with self.assertRaises(ValueError):
            parse_config({"endpoints": [{"name": "a", "url": "https://x.example",
                                         "body_contians": "ok"}]})

    def test_invalid_slo_and_duplicates(self):
        with self.assertRaises(ValueError):
            parse_config({"endpoints": [
                {"name": "a", "url": "https://x.example", "slo_target": 1.5},
                {"name": "a", "url": "https://y.example"}]})

    def test_maintenance_window(self):
        cfg = Config(maintenance=[MaintenanceWindow("m", 100, 200, ["api"])])
        self.assertTrue(cfg.in_maintenance("api", 150))
        self.assertFalse(cfg.in_maintenance("web", 150))
        self.assertFalse(cfg.in_maintenance("api", 200))


class ProbeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def url(self, path):
        return f"http://127.0.0.1:{self.port}{path}"

    def test_http_all_conditions_pass(self):
        ep = Endpoint("api", self.url("/health"), json_path="$.status",
                      json_equals="ok", json_equals_set=True,
                      header_equals={"x-env": "prod"}, body_contains="items",
                      max_latency_ms=5000)
        r = probe(ep)
        self.assertTrue(r.ok, r)
        self.assertTrue(all(r.checks.values()))

    def test_http_json_mismatch_fails(self):
        ep = Endpoint("api", self.url("/degraded"), json_path="$.status",
                      json_equals="ok", json_equals_set=True)
        r = probe(ep)
        self.assertFalse(r.ok)
        self.assertFalse(r.checks["json_path"])
        self.assertTrue(r.checks["status"])

    def test_http_404_expected(self):
        ep = Endpoint("api", self.url("/missing"), expect_status=[404])
        self.assertTrue(probe(ep).ok)

    def test_http_connection_refused_is_data(self):
        sock = socket.socket(); sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]; sock.close()
        r = probe(Endpoint("down", f"http://127.0.0.1:{port}/", timeout_s=2))
        self.assertFalse(r.ok)
        self.assertIsNone(r.status)
        self.assertTrue(r.error)

    def test_tcp_and_dns(self):
        self.assertTrue(probe(Endpoint("tcp", f"127.0.0.1:{self.port}",
                                       kind="tcp")).ok)
        r = probe(Endpoint("dns", "localhost", kind="dns", dns_expect="127."))
        self.assertTrue(r.ok, r)


class SloTest(unittest.TestCase):
    def test_availability_excludes_maintenance(self):
        rows = [result(ok=True), result(ok=False), result(ok=False, maintenance=True)]
        self.assertEqual(availability(rows), 0.5)

    def test_burn_rate(self):
        now = 1_000_000.0
        rows = [result(ok=(i >= 10), ts=now - 60) for i in range(100)]  # 10% errors
        self.assertAlmostEqual(burn_rate(rows, 0.99, 3600, now), 10.0)
        self.assertIsNone(burn_rate(rows, 0.99, 10, now + 10_000))

    def test_percentile(self):
        self.assertEqual(percentile([1, 2, 3, 4], 50), 2.5)
        self.assertIsNone(percentile([], 95))

    def test_report_budget_and_alerts(self):
        now = time.time()
        rows = [result(ok=False, ts=now - 30) for _ in range(50)]
        rep = slo_report("api", 0.99, rows, now=now)
        self.assertEqual(rep.availability, 0.0)
        self.assertLess(rep.budget_remaining_ratio, 0)
        self.assertTrue(any(a["severity"] == "page" for a in rep.alerts))


class StoreAlertTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "t.db")

    def tearDown(self):
        self.store.close(); self.tmp.cleanup()

    def test_roundtrip_and_prune(self):
        self.store.record(result(ts=time.time() - 10 * 86400))
        self.store.record(result())
        self.assertEqual(len(self.store.results("api")), 2)
        self.assertEqual(self.store.prune(older_than_days=1), 1)
        self.assertEqual(len(self.store.results("api")), 1)

    def test_threshold_state_machine(self):
        sent = []
        cfg = Config(endpoints=[], webhooks=[Webhook("ops", "https://h.example/x")])
        engine = AlertEngine(cfg, self.store,
                             sender=lambda h, e: sent.append(e) or (True, "HTTP 200"))
        ep = Endpoint("api", "https://x.example", failure_threshold=3,
                      success_threshold=2)
        self.assertIsNone(engine.process(ep, result(ok=False)))
        self.assertIsNone(engine.process(ep, result(ok=False)))
        event = engine.process(ep, result(ok=False))
        self.assertEqual(event["event"], "down")
        self.assertEqual(len(sent), 1)
        # still down: no repeat page
        self.assertIsNone(engine.process(ep, result(ok=False)))
        # one success is not a recovery
        self.assertIsNone(engine.process(ep, result(ok=True)))
        event = engine.process(ep, result(ok=True))
        self.assertEqual(event["event"], "recovered")
        incidents = self.store.incidents("api")
        self.assertEqual(len(incidents), 1)
        self.assertIsNotNone(incidents[0]["closed"])

    def test_maintenance_never_pages(self):
        cfg = Config(endpoints=[])
        engine = AlertEngine(cfg, self.store, sender=lambda h, e: (True, ""))
        ep = Endpoint("api", "https://x.example", failure_threshold=1)
        self.assertIsNone(engine.process(ep, result(ok=False, maintenance=True)))
        self.assertEqual(self.store.incidents("api"), [])

    def test_payload_styles(self):
        event = {"event": "down", "endpoint": "api", "reason": "boom"}
        self.assertIn("api", payload_for("slack", event)["text"])
        self.assertIn("api", payload_for("discord", event)["content"])
        self.assertEqual(payload_for("generic", event), event)


class ReportTest(unittest.TestCase):
    def test_renderers(self):
        now = time.time()
        rows = [result(ok=True, ts=now - 10), result(ok=False, ts=now)]
        rep = slo_report("api", 0.99, rows, now=now)
        latest = {"api": rows[-1]}
        self.assertIn("DOWN", text_report([rep], latest))
        self.assertIn('probeledger_up{endpoint="api"} 0', prometheus([rep], latest))
        page = html_status([rep], latest, title="<b>Status</b>")
        self.assertIn("&lt;b&gt;", page)          # title is escaped
        self.assertIn("down", page)


if __name__ == "__main__":
    unittest.main()
