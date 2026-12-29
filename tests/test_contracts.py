import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
SKILLS = ROOT / "skills"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
NODE = shutil.which("node")


def load_module(name):
    path = SKILLS / f"{name}-video-download" / "scripts" / "download.py"
    spec = importlib.util.spec_from_file_location(f"skill_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_node(module_name, function_name, args, env=None):
    if not NODE:
        raise unittest.SkipTest("node 不可用")
    module_path = SKILLS / f"{module_name}-video-download" / "scripts" / "download.mjs"
    completed = subprocess.run(
        [
            NODE,
            str(ROOT / "tests" / "node_bridge.mjs"),
            str(module_path),
            function_name,
            json.dumps(args, ensure_ascii=False),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        env=env,
    )
    if completed.returncode != 0:
        raise AssertionError(completed.stderr.strip() or f"node exited {completed.returncode}")
    if "MaxListenersExceededWarning" in completed.stderr:
        raise AssertionError(completed.stderr.strip())
    return json.loads(completed.stdout)


class VideoHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    payload = b"\x00\x00\x00\x18ftypmp42" + bytes(range(256)) * (8 * 1024)

    def log_message(self, _format, *_args):
        return

    def do_HEAD(self):
        if self.path == "/video.mp4":
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(len(self.payload)))
            self.end_headers()
            return
        self.send_error(404)

    def do_GET(self):
        if self.path in ("/video.mp4", "/recover.mp4", "/truncated.mp4"):
            range_header = self.headers.get("Range")
            if range_header and range_header.startswith("bytes="):
                start_text, end_text = range_header[6:].split("-", 1)
                start = int(start_text)
                end = int(end_text) if end_text else len(self.payload) - 1
                chunk = self.payload[start:end + 1]
                self.send_response(206)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Length", str(len(chunk)))
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(self.payload)}")
                self.end_headers()
                self.wfile.write(chunk)
                return
            if self.path == "/recover.mp4":
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(self.payload[:65536])
                self.wfile.flush()
                self.close_connection = True
                return
            if self.path == "/truncated.mp4":
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Length", str(len(self.payload)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(self.payload[:4096])
                self.wfile.flush()
                self.close_connection = True
                return
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(len(self.payload)))
            self.end_headers()
            self.wfile.write(self.payload)
            return
        self.send_error(404)


class ContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), VideoHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.payload = VideoHandler.payload

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_json_stdout_contract_all_scripts(self):
        runners = [("python", [sys.executable])]
        if NODE:
            runners.append(("node", [NODE]))
        for skill in sorted(SKILLS.iterdir()):
            if not skill.is_dir():
                continue
            for runtime, command in runners:
                suffix = "py" if runtime == "python" else "mjs"
                script = skill / "scripts" / f"download.{suffix}"
                with tempfile.TemporaryDirectory() as temp_dir:
                    completed = subprocess.run(
                        command + [str(script), "--json", "not-a-link"],
                        cwd=temp_dir,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        timeout=30,
                    )
                self.assertNotEqual(completed.returncode, 0)
                parsed = json.loads(completed.stdout)
                self.assertIsInstance(parsed, list)
                self.assertFalse(parsed[0]["ok"])
                self.assertNotIn("FAIL ", completed.stdout)
                self.assertIn("FAIL ", completed.stderr)

    def test_metadata_fixtures_python_and_node(self):
        x_data = json.loads((FIXTURES / "x_fxtwitter.json").read_text(encoding="utf-8"))
        x_variants, x_author = load_module("x").extract_variants(x_data, "fxtwitter")
        self.assertEqual(len(x_variants), 2)
        self.assertEqual(x_author, "demo")
        node_x = run_node("x", "extractVariants", [x_data, "fxtwitter"])
        self.assertEqual(len(node_x[0]), 2)
        self.assertEqual(node_x[1], "demo")

        weibo_data = json.loads((FIXTURES / "weibo_component.json").read_text(encoding="utf-8"))
        self.assertEqual(len(load_module("weibo").collect_variants(weibo_data)), 2)
        self.assertEqual(len(run_node("weibo", "collectVariants", [weibo_data])), 2)

        rednote_html = (FIXTURES / "rednote_state.html").read_text(encoding="utf-8")
        py_rednote = load_module("rednote")
        py_state = py_rednote.parse_initial_state(rednote_html)
        py_note = py_state["noteData"]["data"]["noteData"]
        self.assertEqual(len(py_rednote.parse_media_v2(py_note["video"])), 1)
        node_state = run_node("rednote", "parseInitialState", [rednote_html])
        node_note = node_state["noteData"]["data"]["noteData"]
        self.assertEqual(len(run_node("rednote", "parseMediaV2", [node_note["video"]])), 1)

        douyin_item = json.loads((FIXTURES / "douyin_item.json").read_text(encoding="utf-8"))
        self.assertEqual(len(load_module("douyin").build_variants(douyin_item)), 3)
        self.assertEqual(len(run_node("douyin", "buildVariants", [douyin_item])), 3)

        bili_data = json.loads((FIXTURES / "bilibili_playurl.json").read_text(encoding="utf-8"))
        self.assertEqual(load_module("bilibili").pick_quality(bili_data["data"]["accept_quality"], "auto"), 80)
        self.assertEqual(run_node("bilibili", "pickQuality", [bili_data["data"]["accept_quality"], "auto"]), 80)
        escaped_share = "【视频】 https\\://b23.tv/x78JHsK"
        self.assertEqual(load_module("bilibili").extract_links(escaped_share), ["https://b23.tv/x78JHsK"])
        self.assertEqual(run_node("bilibili", "extractLinks", [escaped_share]), ["https://b23.tv/x78JHsK"])

        toutiao_data = json.loads((FIXTURES / "toutiao_playinfo.json").read_text(encoding="utf-8"))
        play_list = toutiao_data["Result"]["Data"]["PlayInfoList"]
        self.assertEqual(load_module("toutiao").pick_quality(play_list, "auto")["Definition"], "1080P")
        self.assertEqual(run_node("toutiao", "pickQuality", [play_list, "auto"])["Definition"], "1080P")

    def test_long_filenames_fit_filesystem_limit(self):
        parts = ["中文标题" * 50, "123456789"]
        for name in ("x", "bilibili", "toutiao", "douyin", "rednote", "weibo"):
            py_name = load_module(name).safe_filename(*parts)
            self.assertLessEqual(len(py_name.encode("utf-8")), 180)
            self.assertTrue(py_name.endswith("_123456789"))
            node_name = run_node(name, "safeFilename", parts)
            self.assertLessEqual(len(node_name.encode("utf-8")), 180)
            self.assertTrue(node_name.endswith("_123456789"))

    def test_termux_detection_all_scripts(self):
        env = os.environ.copy()
        env["TERMUX_VERSION"] = "0.118"
        for name in ("x", "bilibili", "toutiao", "douyin", "rednote", "weibo"):
            old = os.environ.get("TERMUX_VERSION")
            os.environ["TERMUX_VERSION"] = "0.118"
            try:
                self.assertTrue(load_module(name).is_termux())
            finally:
                if old is None:
                    os.environ.pop("TERMUX_VERSION", None)
                else:
                    os.environ["TERMUX_VERSION"] = old
            self.assertTrue(run_node(name, "isTermux", [], env=env))

    def test_python_and_node_download_contract(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            dest = Path(temp_dir) / "python.mp4"
            variant = {"url": f"{self.base_url}/video.mp4", "width": 1280, "height": 720, "bitrate": 1000}
            path, _used = load_module("x").download([variant], str(dest), "demo", False)
            self.assertEqual(Path(path).read_bytes(), self.payload)

            node_dest = Path(temp_dir) / "node.mp4"
            node_path, _used = run_node("x", "download", [[variant], str(node_dest), "demo", False])
            self.assertEqual(Path(node_path).read_bytes(), self.payload)

            toutiao_dest = Path(temp_dir) / "toutiao.mp4"
            entry = {"MainPlayUrl": f"{self.base_url}/video.mp4", "BackupPlayUrl": ""}
            path = load_module("toutiao").download(entry, str(toutiao_dest), "demo", False)
            self.assertEqual(Path(path).read_bytes(), self.payload)
            node_path = run_node("toutiao", "download", [entry, str(Path(temp_dir) / "toutiao-node.mp4"), "demo", False])
            self.assertEqual(Path(node_path).read_bytes(), self.payload)

    def test_truncated_download_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            variant = {"url": f"{self.base_url}/truncated.mp4", "width": 1280, "height": 720, "bitrate": 1000}
            with self.assertRaises(RuntimeError):
                load_module("x").download([variant], str(Path(temp_dir) / "python.mp4"), "demo", False)
            with self.assertRaises(AssertionError):
                run_node("x", "download", [[variant], str(Path(temp_dir) / "node.mp4"), "demo", False])

    def test_bilibili_range_recovery_python_and_node(self):
        segment = {"url": f"{self.base_url}/recover.mp4", "size": len(self.payload)}
        with tempfile.TemporaryDirectory() as temp_dir:
            py_tmp, py_size = load_module("bilibili").download_segment(
                segment, str(Path(temp_dir) / "python")
            )
            self.assertEqual(py_size, len(self.payload))
            self.assertEqual(Path(py_tmp).read_bytes(), self.payload)
            node_tmp, node_size = run_node(
                "bilibili", "downloadSegment", [segment, str(Path(temp_dir) / "node")]
            )
            self.assertEqual(node_size, len(self.payload))
            self.assertEqual(Path(node_tmp).read_bytes(), self.payload)

    def test_installer_scripts_reference_supported_layouts(self):
        shell = (ROOT / "scripts" / "install.sh").read_text(encoding="utf-8")
        powershell = (ROOT / "scripts" / "install.ps1").read_text(encoding="utf-8")
        node = (ROOT / "scripts" / "install.mjs").read_text(encoding="utf-8")
        self.assertIn(".agents/skills", shell)
        self.assertIn(".dsh/skills", shell)
        self.assertIn("DSH_HOME", shell)
        self.assertIn(".agents\\skills", powershell)
        self.assertIn(".dsh\\skills", powershell)
        self.assertIn("DSH_HOME", powershell)
        self.assertIn(".agents", node)
        self.assertIn(".dsh", node)
        self.assertIn("DSH_HOME", node)

    @unittest.skipIf(sys.platform == "win32", "install.sh 仅适用于 POSIX")
    def test_unix_installer_defaults_to_agents_directory(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            env = os.environ.copy()
            env["HOME"] = temp_dir
            completed = subprocess.run(
                [str(ROOT / "scripts" / "install.sh")],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
                env=env,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            target = Path(temp_dir) / ".agents" / "skills"
            self.assertEqual(len([item for item in target.iterdir() if item.is_dir()]), 6)

    @unittest.skipIf(sys.platform == "win32", "install.sh 仅适用于 POSIX")
    def test_unix_installer_supports_dsh_go_layout(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            env = os.environ.copy()
            env["HOME"] = temp_dir
            env.pop("DSH_HOME", None)
            env.pop("TERMUX_VERSION", None)
            completed = subprocess.run(
                [str(ROOT / "scripts" / "install.sh"), "--layout", "dsh-go"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
                env=env,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            target = Path(temp_dir) / ".dsh" / "skills"
            self.assertEqual(len([item for item in target.iterdir() if item.is_dir()]), 6)

    @unittest.skipIf(sys.platform == "win32", "install.sh 仅适用于 POSIX")
    def test_unix_installer_honors_dsh_home(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            env = os.environ.copy()
            env["HOME"] = temp_dir
            env["DSH_HOME"] = str(Path(temp_dir) / "custom-dsh")
            env.pop("TERMUX_VERSION", None)
            completed = subprocess.run(
                [str(ROOT / "scripts" / "install.sh"), "--layout", "dsh-go"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
                env=env,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            target = Path(env["DSH_HOME"]) / "skills"
            self.assertEqual(len([item for item in target.iterdir() if item.is_dir()]), 6)

    @unittest.skipUnless(NODE, "node 不可用")
    def test_node_installer_supports_dsh_go_layout(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            env = os.environ.copy()
            env["HOME"] = temp_dir
            env["DSH_HOME"] = str(Path(temp_dir) / "custom-dsh")
            env.pop("TERMUX_VERSION", None)
            completed = subprocess.run(
                [NODE, str(ROOT / "scripts" / "install.mjs"), "--layout", "dsh-go"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
                env=env,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            target = Path(env["DSH_HOME"]) / "skills"
            self.assertEqual(len([item for item in target.iterdir() if item.is_dir()]), 6)

    @unittest.skipUnless(NODE, "node 不可用")
    def test_node_installer_rejects_dsh_layout_from_termux(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            env = os.environ.copy()
            env["HOME"] = temp_dir
            env["TERMUX_VERSION"] = "0.119"
            env.pop("DSH_HOME", None)
            completed = subprocess.run(
                [NODE, str(ROOT / "scripts" / "install.mjs"), "--layout", "dsh-go"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
                env=env,
            )
            self.assertNotEqual(completed.returncode, 0)
            self.assertIn("dsh-go 布局必须在 dsh-go 本机引擎终端内运行", completed.stderr)

    @unittest.skipIf(sys.platform == "win32", "install.sh 仅适用于 POSIX")
    def test_unix_installer_rejects_dsh_layout_from_termux(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            env = os.environ.copy()
            env["HOME"] = temp_dir
            env["TERMUX_VERSION"] = "0.119"
            env.pop("DSH_HOME", None)
            completed = subprocess.run(
                [str(ROOT / "scripts" / "install.sh"), "--layout", "dsh-go"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
                env=env,
            )
            self.assertNotEqual(completed.returncode, 0)
            self.assertIn("dsh-go 布局必须在 dsh-go 本机引擎终端内运行", completed.stderr)

    @unittest.skipUnless(sys.platform == "win32", "PowerShell 安装器仅在 Windows 运行")
    def test_windows_installer_defaults_to_agents_directory(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            env = os.environ.copy()
            env["USERPROFILE"] = temp_dir
            completed = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(ROOT / "scripts" / "install.ps1"),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
                env=env,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            target = Path(temp_dir) / ".agents" / "skills"
            self.assertEqual(len([item for item in target.iterdir() if item.is_dir()]), 6)

    @unittest.skipUnless(sys.platform == "win32", "PowerShell 安装器仅在 Windows 运行")
    def test_windows_installer_supports_dsh_go_layout(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            env = os.environ.copy()
            env["USERPROFILE"] = temp_dir
            env["DSH_HOME"] = str(Path(temp_dir) / "custom-dsh")
            completed = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(ROOT / "scripts" / "install.ps1"),
                    "-Layout",
                    "dsh-go",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
                env=env,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            target = Path(env["DSH_HOME"]) / "skills"
            self.assertEqual(len([item for item in target.iterdir() if item.is_dir()]), 6)

    def test_validator_uses_real_yaml(self):
        validator = load_module_from_path("validator", ROOT / "scripts" / "validate_skills.py")
        with tempfile.TemporaryDirectory() as temp_dir:
            skill = Path(temp_dir) / "bad-skill"
            skill.mkdir()
            (skill / "SKILL.md").write_text(
                "---\nname: bad-skill\ndescription: [unterminated\n---\n\n# Bad\n",
                encoding="utf-8",
            )
            errors = validator.check_skill(skill)
            self.assertTrue(any("不是合法 YAML" in error for error in errors))

    def test_validator_handles_non_utf8_console(self):
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "cp1252"
        completed = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "validate_skills.py")],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
            env=env,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("校验通过", completed.stdout)


def load_module_from_path(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


if __name__ == "__main__":
    unittest.main()
