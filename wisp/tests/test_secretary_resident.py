"""Exercise the resident engine wire contract on a real private UNIX socket."""
import contextlib
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "extensions/core"))
import local_secretary as secretary

V1 = "local-secretary-v1"
V2 = "local-secretary-v2"
PROMPT = [{"role": "user", "content": "請先查費用。"}]
DRAFT = {"intent": "clarify", "draft": "請提供含稅金額。", "risk": "費用未明", "basis": "沒有書面報價",
         "recommendation": "請先查詢", "facts": [], "gaps": [], "gap_ids": [], "protections": [], "protection_ids": []}


class TestGPUAdmission(unittest.TestCase):
    def probe(self, free, *, available=True, bf16=True, total=24 * 1024**3):
        cuda = SimpleNamespace(is_available=Mock(return_value=available),
                               is_bf16_supported=Mock(return_value=bf16),
                               mem_get_info=Mock(return_value=(free, total)))
        return secretary._gpu_admission(SimpleNamespace(cuda=cuda)), cuda

    def test_preflight_and_resident_worker_share_a_single_memory_floor(self):
        at_floor = secretary.MIN_GPU_BYTES
        for free, state in ((at_floor, "ready"), (at_floor - 1, "SECRETARY_BUSY")):
            with self.subTest(free=free):
                result, cuda = self.probe(free)
                self.assertEqual(result["status"], state)
                self.assertEqual(result["minimum_free_bytes"], at_floor)
                self.assertEqual(result["free_bytes"], free)
                cuda.mem_get_info.assert_called_once_with()

    def test_preflight_rejects_an_incompatible_runtime_without_loading_weights(self):
        for available, bf16 in ((False, False), (True, False)):
            with self.subTest(available=available, bf16=bf16):
                result, cuda = self.probe(secretary.MIN_GPU_BYTES, available=available, bf16=bf16)
                self.assertEqual(result["status"], "SECRETARY_UNAVAILABLE")
                cuda.mem_get_info.assert_not_called()
        for free, total in ((0, 0), (-1, 100), (105, 100)):
            with self.subTest(free=free, total=total):
                result, _ = self.probe(free, total=total)
                self.assertEqual(result["status"], "SECRETARY_UNAVAILABLE")


class TestResident(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="wsp-")
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.sock = self.directory / "review.sock"
        self.called = []
        self.profile = self.directory / "profile"
        self.config = self.profile / secretary.CONFIG
        self.config.parent.mkdir(parents=True)
        self.config.write_text(secretary.json.dumps({"socket": str(self.sock)}))
        self.config.chmod(0o600)

    def generate(self, engine, messages):
        self.called.append((engine, messages))
        return DRAFT, 73

    @contextlib.contextmanager
    def resident(self, generate=None):
        with secretary.resident_server(self.sock, generate or self.generate) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                yield
            finally:
                server.shutdown()
                thread.join(3)

    def test_live_discovery_lists_both_gpu_adapters(self):
        with self.resident():
            self.assertEqual([(r["id"], r["status"], r["device"]) for r in secretary.catalog(self.profile)["engines"]],
                             [(V1, "configured", "cuda"), (V2, "configured", "cuda")])

    def test_unreachable_service_is_unavailable(self):
        self.assertEqual(secretary.catalog(self.profile)["engines"][0]["status"], "unavailable")
        with self.assertRaisesRegex(secretary.SecretaryError, "^SECRETARY_UNAVAILABLE$"):
            secretary.review(self.profile, V1, PROMPT)

    def test_same_server_switches_adapters_on_consecutive_calls(self):
        with self.resident():
            a = secretary.review(self.profile, V1, PROMPT)
            b = secretary.review(self.profile, V2, PROMPT)
        self.assertEqual([a["engine"], b["engine"]], [V1, V2])
        self.assertEqual([entry[0] for entry in self.called], [V1, V2])
        self.assertEqual(a["review"], DRAFT)
        self.assertTrue(b["action_required"])
        self.assertEqual(b["inference"]["output_tokens"], 73)
        self.assertEqual(self.called[0][1][-1], PROMPT[0])

    def test_private_permission_rules(self):
        with self.resident():
            self.assertEqual(self.sock.stat().st_mode & 0o777, 0o600)
            self.sock.chmod(0o660)
            with self.assertRaisesRegex(secretary.SecretaryError, "^SECRETARY_UNAVAILABLE$"):
                secretary.review(self.profile, V1, PROMPT)

    def test_cannot_bind_in_world_searchable_directory(self):
        self.directory.chmod(0o755)
        with self.assertRaisesRegex(secretary.SecretaryError, "^SECRETARY_UNAVAILABLE$"):
            with secretary.resident_server(self.sock, self.generate):
                self.fail("unsafe socket opened")

    def test_server_rejects_symlink_socket_path(self):
        self.sock.symlink_to(self.directory / "untouched")
        with self.assertRaisesRegex(secretary.SecretaryError, "^SECRETARY_UNAVAILABLE$"):
            with secretary.resident_server(self.sock, self.generate):
                self.fail("symlink accepted")
        self.assertTrue(self.sock.is_symlink())

    def test_does_not_remove_an_active_socket(self):
        with self.resident():
            with self.assertRaisesRegex(secretary.SecretaryError, "^SECRETARY_UNAVAILABLE$"):
                with secretary.resident_server(self.sock, self.generate):
                    self.fail("replaced active socket")
            self.assertEqual(secretary.review(self.profile, V1, PROMPT)["review"], DRAFT)

    def test_invalid_engine_rejected_before_generation(self):
        with self.resident():
            with self.assertRaisesRegex(secretary.SecretaryError, "^SECRETARY_ENGINE_UNKNOWN$"):
                secretary.review(self.profile, "unapproved-asset", PROMPT)
            self.assertEqual(self.called, [])

    def test_raw_invalid_requests_do_not_echo_inputs(self):
        with self.resident(), socket.socket(socket.AF_UNIX) as conn:
            conn.connect(str(self.sock))
            conn.sendall(b'{"secret":"synthetic marker"}\n')
            response = conn.makefile("rb").readline()
        self.assertEqual(secretary.json.loads(response), {"error": "SECRETARY_INPUT_INVALID"})
        self.assertNotIn(b"synthetic marker", response)

    def test_busy_workers_reject_second_generation_but_health_stays_live(self):
        in_generation = threading.Event()
        finish = threading.Event()
        answers = []

        def decode(engine, messages):
            in_generation.set()
            if not finish.wait(3):
                raise AssertionError("test did not release decode")
            return self.generate(engine, messages)

        with self.resident(decode):
            first = threading.Thread(target=lambda: answers.append(secretary.review(self.profile, V1, PROMPT)))
            first.start()
            try:
                self.assertTrue(in_generation.wait(2))
                self.assertEqual(secretary.catalog(self.profile)["engines"][0]["status"], "configured")
                with self.assertRaisesRegex(secretary.SecretaryError, "^SECRETARY_BUSY$"):
                    secretary.review(self.profile, V2, PROMPT)
            finally:
                finish.set()
                first.join(4)
        self.assertEqual(answers[0]["engine"], V1)

    def test_generation_failure_exposes_only_typed_code(self):
        def decode(*args):
            raise RuntimeError("synthetic data must be filtered")
        with self.resident(decode):
            with self.assertRaisesRegex(secretary.SecretaryError, "^SECRETARY_UNAVAILABLE$"):
                secretary.review(self.profile, V2, PROMPT)

    def test_presence_of_socket_config_never_falls_back_to_cpu(self):
        self.config.write_text(secretary.json.dumps({"socket": str(self.sock), "device": "cpu"}))
        self.assertEqual(secretary.catalog(self.profile)["engines"][0]["status"], "unavailable")
        with self.assertRaisesRegex(secretary.SecretaryError, "^SECRETARY_UNAVAILABLE$"):
            secretary.review(self.profile, V1, PROMPT)
