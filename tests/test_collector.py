from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "qq-wechat-task-collector"
sys.path.insert(0, str(SKILL))

from collector.bootstrap import apply_detected_paths  # noqa: E402
from collector.daterange import DateRange, resolve_date_range  # noqa: E402
from collector.exporter import export_qce, export_wechat  # noqa: E402
from collector.extract import analyze  # noqa: E402
from collector.ingest import ingest_path  # noqa: E402
from collector.layout import migrate_group_layout, migrate_task_layout  # noqa: E402
from collector.qq_login import qq_uin_candidates  # noqa: E402
from collector.qq_v8 import v8_status  # noqa: E402
from collector.runtime import _download_bundle, bundle_manifest, start_qce, verify_bundle  # noqa: E402
from collector.pdf_report import render_pdf_bundle  # noqa: E402
from collector.schedule import build_rows, render_schedule  # noqa: E402
from collector.settings_ui import _update_config  # noqa: E402
from collector.util import default_config  # noqa: E402
from collector.workspace import build_workspace  # noqa: E402


class GtmTests(unittest.TestCase):
    def test_default_config_prefers_framework_for_latest_qq(self) -> None:
        self.assertEqual(default_config()["qce"]["adapter"], "framework")

    def test_qq_pipeline(self) -> None:
        fixture = ROOT / "tests" / "fixtures" / "qq_messages.json"
        doc = ingest_path(fixture, platform="qq", group_name="2026数据结构课程群", start=None, end=None)
        analysis = analyze(doc, preset={"priority_keywords": ["截止"]})
        self.assertEqual(analysis["stats"]["message_count"], 4)
        self.assertEqual(len([e for e in analysis["events"] if e["kind"] == "task"]), 3)
        self.assertEqual(len([e for e in analysis["events"] if e["kind"] == "event"]), 1)
        meeting = next(e for e in analysis["events"] if "组会" in e["title"])
        self.assertEqual(meeting["kind"], "event")
        design = next(e for e in analysis["events"] if "数据结构" in e["title"])
        self.assertEqual(design["due"][:10], "2026-10-15")
        self.assertEqual(len(design["attachments"]), 1)
        with tempfile.TemporaryDirectory() as tmp:
            built = build_workspace(analysis, Path(tmp))
            rows = build_rows(analysis, task_root=Path(tmp), task_dirs=built["task_dirs"])
            outputs = render_schedule(rows, Path(tmp) / "schedule", group="2026数据结构课程群", timezone="Asia/Shanghai")
            self.assertTrue(Path(outputs["xlsx"]).is_file())
            self.assertTrue(Path(outputs["ics"]).is_file())
            folder = Path(built["tasks"][-1]["folder"])
            internal = folder / ".internal"
            self.assertTrue((internal / "任务初步流程书.md").is_file())
            self.assertTrue((internal / "附件摘要.md").is_file())
            self.assertIn("数据结构课程设计报告", (internal / "附件摘要.md").read_text(encoding="utf-8"))
            self.assertFalse((folder / "任务初步流程书.md").exists())
            self.assertFalse((folder / "附件摘要.md").exists())

    def test_pdf_bundle_and_local_task_links(self) -> None:
        fixture = ROOT / "tests" / "fixtures" / "qq_messages.json"
        doc = ingest_path(fixture, platform="qq")
        analysis = analyze(doc, preset={"priority_keywords": ["ddl"]})
        with tempfile.TemporaryDirectory() as tmp:
            task_root = Path(tmp)
            built = build_workspace(analysis, task_root)
            rows = build_rows(analysis, task_root=task_root, task_dirs=built["task_dirs"])
            schedule_dir = Path(built["group_root"]) / ".internal" / "schedule"
            render_schedule(rows, schedule_dir, group="test-group", timezone="Asia/Shanghai")
            markdown = (schedule_dir / "日程安排.md").read_text(encoding="utf-8")
            self.assertIn("打开任务文件夹", markdown)
            self.assertIn("file:///", markdown)
            self.assertIn(".internal", markdown)
            self.assertIn("folder_uri", rows[0])

            def fake_pdf(markdown_path, pdf_path, **kwargs):
                Path(pdf_path).write_bytes(b"%PDF-1.4\n" + b"0" * 2048)

            config = {
                "task_root": str(task_root),
                "timezone": "Asia/Shanghai",
                "pdf": {
                    "enabled": True,
                    "theme": "warm-academic",
                    "author": "test",
                    "include_task_pdfs": True,
                    "create_delivery_index": True,
                    "toc": True,
                },
            }
            with patch("collector.pdf_report._run_md2pdf", side_effect=fake_pdf):
                result = render_pdf_bundle(
                    rows,
                    analysis,
                    built,
                    schedule_dir,
                    group="test-group",
                    config=config,
                )
            self.assertTrue(Path(result["schedule_pdf"]).is_file())
            self.assertEqual(Path(result["schedule_pdf"]).parent, Path(built["group_root"]))
            self.assertEqual(Path(result["schedule_pdf"]).name, "日程总览.pdf")
            self.assertEqual(len(result["task_pdfs"]), 3)
            self.assertTrue(Path(result["delivery_index"]).is_file())
            self.assertEqual(Path(result["delivery_index"]).parent, Path(built["group_root"]) / ".internal")
            self.assertIn("file:///", Path(result["delivery_index"]).read_text(encoding="utf-8"))
            group_root = Path(built["group_root"])
            visible = {item.name for item in group_root.iterdir() if not item.name.startswith(".")}
            self.assertIn("日程总览.pdf", visible)
            self.assertFalse({"_日程", "_运行记录", "交付索引.md"} & visible)
            for task in built["tasks"]:
                task_dir = Path(task["folder"])
                task_visible = {
                    item.name
                    for item in task_dir.iterdir()
                    if not item.name.startswith(".")
                }
                self.assertEqual(task_visible, {"任务简报.pdf"})
                self.assertTrue((task_dir / ".internal" / "任务信息.json").is_file())

    def test_legacy_visible_layout_migrates_into_hidden_internal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            group_root = Path(tmp) / "群"
            task_dir = group_root / "课程设计_2026-10-15"
            (group_root / "_日程").mkdir(parents=True)
            (group_root / "_运行记录" / "run1").mkdir(parents=True)
            (group_root / "_日程" / "日程安排.xlsx").write_text("x", encoding="utf-8")
            (group_root / "_运行记录" / "run1" / "run_manifest.json").write_text("{}", encoding="utf-8")
            (group_root / "交付索引.md").write_text("# index", encoding="utf-8")
            task_dir.mkdir(parents=True)
            (task_dir / "任务信息.json").write_text("{}", encoding="utf-8")
            (task_dir / "来源消息.md").write_text("# source", encoding="utf-8")
            (task_dir / "附件").mkdir()
            (task_dir / "附件" / "a.txt").write_text("a", encoding="utf-8")
            migrate_task_layout(task_dir)
            migrate_group_layout(group_root)
            self.assertTrue((task_dir / ".internal" / "任务信息.json").is_file())
            self.assertTrue((task_dir / ".internal" / "来源消息.md").is_file())
            self.assertTrue((task_dir / ".internal" / "附件" / "a.txt").is_file())
            self.assertTrue((group_root / ".internal" / "schedule" / "日程安排.xlsx").is_file())
            self.assertTrue((group_root / ".internal" / "runs" / "run1" / "run_manifest.json").is_file())
            self.assertTrue((group_root / ".internal" / "交付索引.md").is_file())
            self.assertFalse((group_root / "_日程").exists())
            self.assertFalse((group_root / "_运行记录").exists())
            self.assertFalse((task_dir / "任务信息.json").exists())

    def test_wechat_html_and_nearby_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "wechat"
            shutil.copytree(ROOT / "tests" / "fixtures" / "wechat_export", source)
            doc = ingest_path(
                source,
                platform="wechat",
                group_name="软件工程2026通知群",
                start=None,
                end=None,
            )
            self.assertEqual(doc["message_count"], 2)
            self.assertEqual(doc["messages"][1]["attachments"][0]["name"], "社会实践报告模板.docx")
            analysis = analyze(doc)
            self.assertEqual(len(analysis["events"]), 1)
            task = analysis["events"][0]
            self.assertEqual(task["kind"], "task")
            self.assertIn("社会实践报告", task["title"])
            self.assertEqual(task["due"][:10], "2026-09-20")
            self.assertEqual(len(task["attachments"]), 1)

    def test_start_and_due_from_same_message(self) -> None:
        doc = {
            "platform": "qq",
            "group": {"name": "测试群"},
            "range": {"start": "2026-09-01", "end": "2026-09-30", "timezone": "Asia/Shanghai"},
            "messages": [{
                "id": "d1",
                "timestamp": "2026-09-10T10:00:00+08:00",
                "sender": "老师",
                "type": "text",
                "text": "课程设计项目从9月20日开始，10月1日23:59截止，请提交报告。",
                "attachments": [],
                "links": [],
            }],
        }
        event = analyze(doc)["events"][0]
        self.assertEqual(event["start"][:10], "2026-09-20")
        self.assertEqual(event["due"][:10], "2026-10-01")
        self.assertEqual(event["kind"], "task")

    def test_date_range_presets_and_filter(self) -> None:
        from datetime import date

        current = date(2026, 12, 12)
        last7 = resolve_date_range(range_name="last7d", today=current)
        self.assertEqual(last7.start.isoformat(), "2026-12-06")
        self.assertEqual(last7.end.isoformat(), "2026-12-12")
        custom = resolve_date_range(from_value="2026-09-01", to_value="2026-09-30")
        self.assertEqual(custom.days, 30)
        with self.assertRaises(ValueError):
            DateRange(date(2026, 2, 1), date(2026, 1, 1))
        fixture = ROOT / "tests" / "fixtures" / "qq_messages.json"
        doc = ingest_path(
            fixture,
            platform="qq",
            group_name="范围测试",
            start=date(2026, 9, 20),
            end=date(2026, 9, 30),
        )
        self.assertEqual(doc["schema_version"], 2)
        self.assertEqual(doc["filter_stats"]["input_count"], 4)
        self.assertEqual(doc["filter_stats"]["kept_count"], 2)
        self.assertEqual(doc["filter_stats"]["filter_mode"], "client_date_range")

    def test_setup_does_not_pin_python_without_wechat_dependencies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            python_path = Path(tmp) / "python.exe"
            python_path.write_text("", encoding="utf-8")
            config = {"task_root": str(Path(tmp) / "tasks"), "wechat": {}}
            with patch(
                "collector.bootstrap.detect_environment",
                return_value={
                    "qq": {"uin_source": "qq_data:" + str(Path(tmp) / "qq-data")},
                    "wechat": {"python": str(python_path), "db_dir": ""},
                },
            ), patch("collector.bootstrap._wechat_imports_ok", return_value=False):
                updated, _ = apply_detected_paths(config, Path(tmp) / "tasks")
            self.assertEqual(updated["wechat"]["python"], "")

    def test_setup_selects_framework_for_qq_9937(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = {"task_root": str(Path(tmp) / "tasks"), "wechat": {}}
            with patch(
                "collector.bootstrap.detect_environment",
                return_value={
                    "qq": {
                        "qq_build": "54395",
                        "uin_source": "qq_data:" + str(Path(tmp) / "qq-data"),
                    },
                    "wechat": {},
                },
            ):
                updated, _ = apply_detected_paths(config, Path(tmp) / "tasks")
            self.assertEqual(updated["qce"]["adapter"], "framework")
            self.assertFalse(updated["qce"]["restart_qq"])
            self.assertFalse(updated["qce"]["v8_auto_install"])

    def test_native_qce_rejects_qq_9937_before_injection(self) -> None:
        login = {
            "qq_installed": True,
            "qq_path": str(ROOT / "tests" / "fixtures" / "QQ.exe"),
            "qq_version": "9.9.37-54395",
            "qq_build": "54395",
            "qq_running": False,
            "uin": "123456789",
        }
        with patch("collector.qq_login.detect_qq_login", return_value=login), patch(
            "collector.qq_login.qce_health", return_value={"ok": False}
        ):
            with self.assertRaisesRegex(RuntimeError, "framework"):
                start_qce({"qce": {"adapter": "qce"}}, adapter="qce")

    def test_windows_bundle_manifest(self) -> None:
        manifest = bundle_manifest()
        self.assertEqual(manifest["target"], "windows-x64")
        self.assertEqual(len(manifest["upstreams"]), 2)
        self.assertTrue(manifest["download_url"].startswith("https://github.com/"))
        self.assertEqual(manifest["framework"]["tested_qq_version"], "9.9.37-54395")
        self.assertEqual(manifest["framework"]["launcher"], "napiLoader.bat")
        verified = verify_bundle()
        self.assertEqual(verified["sha256"], manifest["sha256"])
        names = {item["name"]: item for item in manifest["upstreams"]}
        self.assertEqual(names["qq-chat-exporter"]["license"], "GPL-3.0")
        self.assertEqual(names["wechat-chat-export"]["license"], "Apache-2.0")
        self.assertIn("launcher-user.bat", names["qq-chat-exporter"]["entrypoints"]["launcher"])
        self.assertTrue(names["wechat-chat-export"]["entrypoint"].endswith("cli.py"))
        self.assertEqual(names["wechat-chat-export"]["runtime"], "python-venv-3.11-or-3.12")

    def test_runtime_download_verifies_sha256(self) -> None:
        import hashlib

        payload = b"qce-runtime-fixture"
        manifest = {
            "archive": "qce-windows-bundle.tar.zst",
            "download_url": "https://github.com/example/runtime/releases/download/v1/runtime.tar.zst",
            "size": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }

        class Response:
            def __init__(self, body: bytes) -> None:
                self.body = body

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, size: int = -1) -> bytes:
                if not self.body:
                    return b""
                if size < 0:
                    chunk, self.body = self.body, b""
                    return chunk
                chunk, self.body = self.body[:size], self.body[size:]
                return chunk

        with tempfile.TemporaryDirectory() as tmp:
            config = {"exporters": {"runtime_root": tmp}}
            with patch("collector.runtime.urllib.request.urlopen", return_value=Response(payload)):
                downloaded = _download_bundle(config, manifest)
            self.assertEqual(downloaded.read_bytes(), payload)
            self.assertEqual(
                downloaded,
                Path(tmp) / "downloads" / "qce-windows-bundle.tar.zst",
            )

    def test_wechat_windows_native_adapter(self) -> None:
        import json
        from datetime import date
        from subprocess import CompletedProcess

        def fake_run(args, **kwargs):
            out = Path(args[args.index("--out") + 1])
            chat = out / "group"
            chat.mkdir(parents=True)
            (chat / "chat_full_parsed.json").write_text(json.dumps({
                "exporter_version": "1.4.0",
                "chat_type": "group",
                "chat_name": "Windows课程群",
                "messages": [{
                    "local_id": 1,
                    "type": "文本",
                    "sender": "助教",
                    "time": "2026-09-15 10:00:00",
                    "content": "作业请于9月20日18:00前提交报告。",
                    "media": None,
                }],
            }, ensure_ascii=False), encoding="utf-8")
            return CompletedProcess(args, 0, stdout="ok", stderr="")

        with tempfile.TemporaryDirectory() as tmp:
            config = {
                "timezone": "Asia/Shanghai",
                "wechat": {"export_dir": str(Path(tmp) / "out"), "export_files": True, "export_images": False},
            }
            with patch("collector.exporter.ensure_wechat_runtime", return_value={"wechat_python": sys.executable}), patch(
                "collector.exporter.subprocess.run", side_effect=fake_run
            ):
                doc = export_wechat(
                    config,
                    {"alias": "wx", "group_name": "Windows课程群"},
                    date_window=DateRange(date(2026, 9, 1), date(2026, 9, 30)),
                )
        self.assertEqual(doc["source"]["type"], "wechat_windows_native")
        self.assertEqual(doc["message_count"], 1)
        self.assertEqual(doc["messages"][0]["sender"], "助教")
        self.assertEqual(doc["filter_stats"]["kept_count"], 1)

    def test_qce_element_shape(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            payload = {
                "groupName": "QCE测试群",
                "messages": [{
                    "msgId": "q1",
                    "msgTime": 1789000000,
                    "sender": {"nickname": "助教", "uid": "u1"},
                    "elements": [
                        {"elementType": 1, "textElement": {"content": "作业请于10月8日前提交实验报告。"}},
                        {"elementType": 5, "fileElement": {"fileName": "实验说明.pdf", "fileId": "/abc"}},
                    ],
                }],
            }
            path = Path(tmp) / "qce.json"
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            doc = ingest_path(path, platform="qq", group_name="QCE测试群")
            self.assertEqual(doc["message_count"], 1)
            self.assertEqual(doc["messages"][0]["attachments"][0]["name"], "实验说明.pdf")
            self.assertEqual(analyze(doc)["events"][0]["kind"], "task")

    def test_qce_filter_uses_milliseconds(self) -> None:
        from datetime import date

        bodies = []

        def fake_request(base_url, path, token, *, method="GET", body=None, timeout=30):
            bodies.append(body)
            return {"data": {"messages": [], "hasNext": False}}

        with patch("collector.exporter.resolve_qce_group", return_value={"groupCode": "123", "groupName": "群"}), patch(
            "collector.qq_login.resolve_qce_token", return_value=("token", "test")
        ), patch("collector.exporter.qce_request", side_effect=fake_request):
            doc = export_qce(
                {"timezone": "Asia/Shanghai", "qce": {"base_url": "http://127.0.0.1:40653", "timeout_seconds": 5}},
                {"group_code": "123", "group_name": "群", "alias": "test"},
                date_window=DateRange(date(2026, 9, 1), date(2026, 9, 30)),
                token="",
            )
        self.assertEqual(doc["message_count"], 0)
        self.assertEqual(bodies[0]["filter"]["startTime"], 1788192000000)
        self.assertEqual(bodies[0]["filter"]["endTime"], 1790783999999)
        self.assertEqual(doc["filter_stats"]["timestamp_unit"], "seconds; qce_filter_unit=milliseconds")

    def test_card_message_is_not_task(self) -> None:
        doc = {
            "platform": "qq",
            "group": {"name": "测试群"},
            "messages": [{
                "id": "card1",
                "timestamp": "2026-12-12T15:23:35+08:00",
                "sender": "未知成员",
                "type": "card",
                "text": "打卡完成，请提交",
                "attachments": [],
                "links": [],
            }],
        }
        self.assertEqual(analyze(doc)["events"], [])

    def test_v8_status_detects_installed_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            qq_root = Path(tmp) / "qq"
            (qq_root / "plugins" / "snowcat-plugin-qce").mkdir(parents=True)
            (qq_root / "node_modules" / "express").mkdir(parents=True)
            (qq_root / "config").mkdir(parents=True)
            for name in ("QQ.exe", "winmm.dll", "snowcat-boot.js", "napcat.mjs", "qce-server.exe", ".gtm-v8-installed.json"):
                (qq_root / name).write_text("x", encoding="utf-8")
            (qq_root / "plugins" / "snowcat-plugin-qce" / "package.json").write_text("{}", encoding="utf-8")
            (qq_root / "node_modules" / "express" / "package.json").write_text("{}", encoding="utf-8")
            (qq_root / "config" / "plugins.json").write_text("{}", encoding="utf-8")
            login = {
                "qq_installed": True,
                "qq_path": str(qq_root / "QQ.exe"),
                "qq_version": "9.9.37-54395",
                "uin": "123456789",
            }
            with patch("collector.qq_v8.detect_qq_login", return_value=login), patch(
                "collector.qq_v8.qce_health", return_value={"ok": False}
            ), patch("collector.qq_v8.qce_login_state", return_value={"logged_in": False}):
                status = v8_status({"qce": {}})
        self.assertTrue(status["installed"])
        self.assertTrue(all(status["checks"].values()))

    def test_settings_update_task_root_and_adapter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.json"
            task_root = Path(tmp) / "tasks"
            result = _update_config(
                {
                    "task_root": str(task_root),
                    "default_range": "last7d",
                    "qce_adapter": "v8",
                    "qce_v8_auto_install": True,
                    "qce_startup_timeout": "45",
                },
                config_path,
            )
            self.assertEqual(Path(result["settings"]["task_root"]).resolve(), task_root.resolve())
            self.assertEqual(result["settings"]["qce"]["adapter"], "v8")
            self.assertEqual(result["settings"]["qce"]["startup_timeout_seconds"], 45)
            self.assertFalse((task_root / ".gtm-write-test").exists())
            with self.assertRaises(ValueError):
                _update_config({"task_root": str(ROOT / "inside")}, config_path)

    def test_uin_detection_from_qce_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            qce_root = Path(tmp) / "qce"
            (qce_root / "config").mkdir(parents=True)
            (qce_root / "config" / "napcat_123456789.json").write_text("{}", encoding="utf-8")
            with patch("collector.qq_login.runtime_status", return_value={"qce_dir": str(qce_root)}), patch(
                "collector.qq_login.qq_process_command_lines", return_value=[]
            ), patch("collector.qq_login.qq_data_roots", return_value=[]):
                candidates = qq_uin_candidates({"qce": {}})
        self.assertEqual(candidates[0]["uin"], "123456789")
        self.assertIn("qce_config", candidates[0]["source"])

    def test_wechat_export_root_defaults_to_config_parent(self) -> None:
        from datetime import date
        from subprocess import CompletedProcess

        def fake_run(args, **kwargs):
            out = Path(args[args.index("--out") + 1])
            chat = out / "群"
            chat.mkdir(parents=True)
            (chat / "chat_full_parsed.json").write_text(json.dumps({
                "exporter_version": "1.4.0",
                "chat_type": "group",
                "chat_name": "群",
                "messages": [{
                    "local_id": 1,
                    "type": "文本",
                    "sender": "助教",
                    "time": "2026-09-15 10:00:00",
                    "content": "作业请于9月20日18:00前提交报告。",
                    "media": None,
                }],
            }, ensure_ascii=False), encoding="utf-8")
            return CompletedProcess(args, 0, stdout="ok", stderr="")

        with tempfile.TemporaryDirectory() as tmp:
            config = {
                "timezone": "Asia/Shanghai",
                "_config_path": str(Path(tmp) / "config.json"),
                "wechat": {"export_files": True, "export_images": False},
            }
            with patch("collector.exporter.ensure_wechat_runtime", return_value={"wechat_python": sys.executable}), patch(
                "collector.exporter.subprocess.run", side_effect=fake_run
            ), patch("collector.exporter._cleanup_wechat_sensitive_cache", return_value={"ok": True}):
                doc = export_wechat(
                    config,
                    {"alias": "wx", "group_name": "群"},
                    date_window=DateRange(date(2026, 9, 1), date(2026, 9, 30)),
                )
            output_dir = Path(doc["source"]["output_dir"])
            self.assertEqual(output_dir.parent, Path(tmp) / "wechat-export")
            self.assertTrue((output_dir / "群" / "chat_full_parsed.json").is_file())

    def test_wechat_openim_sender_prefix_cleaned(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "wechat.json"
            path.write_text(json.dumps({
                "chat_name": "群",
                "messages": [{
                    "local_id": 1,
                    "type": "文本",
                    "sender": "讯飞AI大学堂YoYo",
                    "sender_username": "25984982278805650@openim",
                    "time": "2026-12-11 17:37:29",
                    "content": "25984982278805650@openim:\n@所有人 请大家今晚10点前确认队长",
                }],
            }, ensure_ascii=False), encoding="utf-8")
            doc = ingest_path(path, platform="wechat", group_name="群")
        self.assertEqual(doc["messages"][0]["sender"], "讯飞AI大学堂YoYo")
        self.assertTrue(doc["messages"][0]["text"].startswith("@所有人"))
        self.assertNotIn("25984982278805650@openim", doc["messages"][0]["text"])

    def test_tonight_deadline_and_required_dirs(self) -> None:
        doc = {
            "platform": "wechat",
            "group": {"name": "群"},
            "messages": [{
                "id": "1",
                "timestamp": "2026-12-11T17:37:29+08:00",
                "sender": "助教",
                "type": "text",
                "text": "作业请大家今晚10点前提交",
                "attachments": [],
                "links": [],
            }],
        }
        analysis = analyze(doc)
        event = analysis["events"][0]
        self.assertEqual(event["due"], "2026-12-11T22:00+08:00")
        with tempfile.TemporaryDirectory() as tmp:
            built = build_workspace(analysis, Path(tmp))
            folder = Path(built["tasks"][0]["folder"])
            internal = folder / ".internal"
            self.assertTrue((internal / "附件").is_dir())
            self.assertTrue((internal / "资料").is_dir())
            self.assertTrue((internal / "资料" / "资料索引.md").is_file())
            self.assertFalse((folder / "附件").exists())
            self.assertFalse((folder / "资料").exists())
