from __future__ import annotations

import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from core import coding_agent
from actions import dev_agent


class CodingAgentTests(unittest.TestCase):
    def setUp(self):
        with coding_agent._JOB_LOCK:
            coding_agent._JOBS.clear()
            coding_agent._RUNNING_APPS.clear()

    def test_new_build_uses_unique_folder_without_overwriting(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            with patch.object(coding_agent.Path, "home", return_value=home):
                first = coding_agent._project_root("build", "", "Build a portfolio")
                (first / "keep.txt").write_text("keep", encoding="utf-8")

                second = coding_agent._project_root("build", "", "Build a portfolio")

            self.assertNotEqual(first, second)
            self.assertEqual((first / "keep.txt").read_text(encoding="utf-8"), "keep")

    def test_generated_paths_reject_traversal_and_secrets(self):
        with self.assertRaisesRegex(ValueError, "unsafe generated path"):
            coding_agent._validate_response({
                "files": [{"path": "../outside.py", "content": "pass"}],
            })

        with self.assertRaisesRegex(ValueError, "sensitive-looking"):
            coding_agent._validate_response({
                "files": [{"path": ".env", "content": "TOKEN=bad"}],
            })
        with self.assertRaisesRegex(ValueError, "unsafe generated path"):
            coding_agent._validate_response({
                "files": [{"path": "C:/outside.py", "content": "pass"}],
            })

    def test_generated_paths_cannot_target_reserved_directories(self):
        for path in (".git/hooks/post-checkout", ".karen-backups/old.py", ".venv/bin/tool"):
            with self.subTest(path=path):
                with self.assertRaisesRegex(ValueError, "reserved folder"):
                    coding_agent._validate_response({
                        "files": [{"path": path, "content": "pass"}],
                    })

    def test_generated_commands_must_be_allowlisted_and_argument_based(self):
        _, _, commands = coding_agent._validate_response({
            "files": [{"path": "main.py", "content": "print('ok')"}],
            "commands": [["python", "-m", "pytest"]],
        })
        self.assertEqual(commands, [["python", "-m", "pytest"]])

        with self.assertRaisesRegex(ValueError, "argument lists"):
            coding_agent._validate_response({
                "files": [{"path": "main.py", "content": "pass"}],
                "commands": ["python -m pytest; whoami"],
            })

        with self.assertRaisesRegex(ValueError, "shell syntax"):
            coding_agent._validate_response({
                "files": [{"path": "main.py", "content": "pass"}],
                "commands": [["python", "-m", "pytest", ";", "whoami"]],
            })

        with self.assertRaisesRegex(ValueError, "outside KAREN"):
            coding_agent._validate_response({
                "files": [{"path": "main.py", "content": "pass"}],
                "commands": [["powershell", "-Command", "Remove-Item"]],
            })

    def test_existing_files_are_backed_up_before_replacement(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            target = root / "app.py"
            target.write_text("before = True\n", encoding="utf-8")
            files = [{"path": "app.py", "content": "after = True\n"}]

            changed = coding_agent._apply_files(root, files, "job123")

            backup = root / ".karen-backups" / "job123" / "app.py"
            self.assertEqual(changed, ["app.py"])
            self.assertEqual(target.read_text(encoding="utf-8"), "after = True\n")
            self.assertEqual(backup.read_text(encoding="utf-8"), "before = True\n")

    def test_partial_file_write_rolls_back_before_reporting_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            first = root / "first.txt"
            second = root / "second.txt"
            first.write_text("original", encoding="utf-8")
            real_replace = coding_agent.os.replace
            calls = 0

            def replace_with_one_failure(source, target):
                nonlocal calls
                calls += 1
                if calls == 2:
                    raise OSError("simulated write failure")
                return real_replace(source, target)

            with patch.object(coding_agent.os, "replace", side_effect=replace_with_one_failure):
                with self.assertRaisesRegex(OSError, "simulated write failure"):
                    coding_agent._apply_files(root, [
                        {"path": "first.txt", "content": "changed"},
                        {"path": "second.txt", "content": "new"},
                    ], "rollback")

            self.assertEqual(first.read_text(encoding="utf-8"), "original")
            self.assertFalse(second.exists())

    def test_project_context_excludes_secrets_and_build_directories(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "app.py").write_text("print('safe')", encoding="utf-8")
            (root / ".env").write_text("API_KEY=private", encoding="utf-8")
            (root / "node_modules").mkdir()
            (root / "node_modules" / "package.js").write_text("private", encoding="utf-8")

            context = coding_agent._project_context(root)

            self.assertIn("print('safe')", context)
            self.assertNotIn("API_KEY", context)
            self.assertNotIn("node_modules", context)

    def test_project_search_redacts_credentials(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "app.py").write_text(
                'API_KEY = "my-private-value"\nprint("ready")\n',
                encoding="utf-8",
            )

            result = coding_agent.search_project(str(root), "API_KEY")

            self.assertIn("app.py:1", result)
            self.assertNotIn("my-private-value", result)

    def test_git_status_is_read_only_and_handles_non_repository(self):
        with tempfile.TemporaryDirectory() as temporary:
            completed = coding_agent.subprocess.CompletedProcess(
                args=["git"], returncode=128, stdout="", stderr="not a repository",
            )
            with patch.object(coding_agent.subprocess, "run", return_value=completed) as run:
                result = coding_agent.git_status(temporary)

            self.assertIn("did not initialize", result)
            self.assertFalse(run.call_args.kwargs["shell"])
            self.assertIn("GIT_OPTIONAL_LOCKS", run.call_args.kwargs["env"])

    def test_secrets_are_redacted_from_source_and_command_output(self):
        text = 'API_KEY = "my-private-value"\nkey = "AIza123456789012345678901234567890123"\n'
        redacted = coding_agent._redact_secrets(text)
        self.assertNotIn("my-private-value", redacted)
        self.assertNotIn("AIza", redacted)

    def test_command_runner_uses_no_shell_and_redacts_output(self):
        completed = coding_agent.subprocess.CompletedProcess(
            args=["python"], returncode=0,
            stdout='API_KEY = "my-private-value"', stderr="",
        )
        with tempfile.TemporaryDirectory() as temporary, \
                patch.object(coding_agent.subprocess, "run", return_value=completed) as run:
            results = coding_agent._run_commands(
                Path(temporary), [["python", "-m", "pytest"]],
            )

        self.assertEqual(results[0]["returncode"], 0)
        self.assertNotIn("my-private-value", results[0]["output"])
        self.assertFalse(run.call_args.kwargs["shell"])
        self.assertNotIn("API_KEY", run.call_args.kwargs["env"])

    def test_dependency_install_targets_project_venv_and_backups_manifests(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            package = root / "package.json"
            package.write_text('{"scripts": {}}', encoding="utf-8")
            commands = [["python", "-m", "pip", "install", "example"]]
            venv_python = root / ".venv" / "Scripts" / "python.exe"
            completed = coding_agent.subprocess.CompletedProcess(
                args=["python"], returncode=0, stdout="", stderr="",
            )
            with patch.object(coding_agent, "_ensure_project_venv", return_value=venv_python), \
                    patch.object(coding_agent.subprocess, "run", return_value=completed) as run:
                coding_agent._backup_dependency_files(root, "job789", commands)
                coding_agent._run_commands(root, commands)

            self.assertEqual(
                run.call_args.args[0][:2],
                [str(venv_python), "-m"],
            )
            backup = root / ".karen-backups" / "job789-before-install" / "package.json"
            self.assertEqual(backup.read_text(encoding="utf-8"), '{"scripts": {}}')

    def test_static_python_check_reports_syntax_error(self):
        errors = coding_agent._static_python_check(Path("."), [
            {"path": "broken.py", "content": "def broken(:\n    pass\n"},
        ])

        self.assertTrue(errors[0].startswith("broken.py:"))

    def test_syntax_repair_is_limited_to_planned_paths(self):
        response = {
            "files": [{"path": "main.py", "content": "print('fixed')\n"}],
            "commands": [],
        }
        with patch.object(coding_agent, "_model_response", return_value=response):
            repaired = coding_agent._repair_syntax_once(
                Path("."), "Fix syntax", "build",
                [{"path": "main.py", "content": "def broken(:\n"}],
            )
        self.assertEqual(repaired[0]["content"], "print('fixed')\n")

        response["files"] = [{"path": "other.py", "content": "pass\n"}]
        with patch.object(coding_agent, "_model_response", return_value=response):
            with self.assertRaisesRegex(ValueError, "outside the planned change list"):
                coding_agent._repair_syntax_once(
                    Path("."), "Fix syntax", "build",
                    [{"path": "main.py", "content": "def broken(:\n"}],
                )

    def test_launch_command_detection_is_project_type_specific(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "main.py").write_text("print('hello')", encoding="utf-8")
            self.assertEqual(
                coding_agent._detect_launch_command(root),
                [coding_agent.sys.executable, "main.py"],
            )
            (root / "main.py").unlink()
            (root / "package.json").write_text(
                '{"scripts": {"dev": "vite --host"}}', encoding="utf-8",
            )
            self.assertEqual(
                coding_agent._detect_launch_command(root),
                ["npm", "run", "dev"],
            )

    def test_run_request_waits_for_confirmation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "app.py").write_text("print('hello')", encoding="utf-8")
            approval = {}
            confirm = types.SimpleNamespace(
                request=lambda **kwargs: approval.update(kwargs) or "status=started"
            )
            with patch.dict(sys.modules, {"core.confirm": confirm}), \
                    patch.object(coding_agent, "_approved_app_launch", return_value="started") as launch:
                job = coding_agent.run_project(
                    str(root), player=types.SimpleNamespace(show_review=lambda *_args: None),
                )
                self.assertEqual(job.status, "awaiting_approval")
                launch.assert_not_called()
                self.assertIn("executes project code", approval["detail"])
                approval["run"]()
                launch.assert_called_once()

    def test_dev_agent_status_uses_runtime_job_registry(self):
        result = dev_agent.run({"mode": "status", "job_id": "missing"})
        self.assertIn("No coding-agent job", result)
        self.assertEqual(dev_agent.TOOL["name"], "dev_agent")
        self.assertIs(dev_agent.TOOL["handler"], dev_agent.run)
        self.assertIn("query", dev_agent.TOOL["parameters"]["properties"])

    def test_search_mode_routes_query_to_selected_project(self):
        with tempfile.TemporaryDirectory() as temporary:
            player = types.SimpleNamespace(current_file=temporary)
            with patch.object(
                coding_agent, "search_project", return_value="Found",
            ) as search:
                result = dev_agent.run(
                    {"mode": "search", "query": "needle"},
                    player=player,
                )
        self.assertEqual(result, "Found")
        self.assertEqual(search.call_args.args[1], "needle")

    def test_action_only_accepts_the_user_selected_project_folder(self):
        with tempfile.TemporaryDirectory() as temporary:
            selected = Path(temporary).resolve()
            player = types.SimpleNamespace(current_file=str(selected))
            self.assertEqual(
                dev_agent._authorized_folder(player, "", "improve"),
                str(selected),
            )
            with self.assertRaisesRegex(ValueError, "not the folder selected"):
                dev_agent._authorized_folder(player, str(selected.parent), "improve")
        with self.assertRaisesRegex(ValueError, "selected through the project picker"):
            dev_agent._authorized_folder(None, "C:/arbitrary/path", "build")

    def test_existing_project_write_waits_for_confirmation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            target = root / "app.py"
            target.write_text("before = True\n", encoding="utf-8")
            job = coding_agent.CodingJob("job456", "improve app", "improve", str(root))
            coding_agent._remember(job)
            player = types.SimpleNamespace(
                show_code_job=lambda _job: None,
                show_review=lambda *_args: None,
            )
            approval = {}
            confirm = types.SimpleNamespace(
                request=lambda **kwargs: approval.update(kwargs) or "status=started"
            )
            response = {
                "plan": ["Update app."],
                "files": [{"path": "app.py", "content": "after = True\n"}],
                "commands": [],
            }
            with patch.dict(sys.modules, {"core.confirm": confirm}), \
                    patch.object(coding_agent, "_model_response", return_value=response):
                coding_agent._execute_job(job, player)

            self.assertEqual(target.read_text(encoding="utf-8"), "before = True\n")
            self.assertEqual(job.status, "awaiting_approval")
            self.assertIn("app.py", approval["detail"])
            approval["run"]()
            self.assertEqual(target.read_text(encoding="utf-8"), "after = True\n")
            self.assertEqual(job.status, "completed")

    def test_build_job_generates_project_and_reports_python_syntax_check(self):
        response = {
            "plan": ["Create a small runnable entry point."],
            "files": [{"path": "main.py", "content": "print('hello')\n"}],
            "commands": [],
        }
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            job = coding_agent.CodingJob(
                "build001", "Build a hello project", "build", "",
            )
            coding_agent._remember(job)
            updates = []
            player = types.SimpleNamespace(
                show_code_job=updates.append,
                show_content=lambda title, body: updates.append((title, body)),
            )
            with patch.object(coding_agent.Path, "home", return_value=home), \
                    patch.object(coding_agent, "_model_response", return_value=response):
                coding_agent._execute_job(job, player)

            project = home / "Documents" / "KARENProjects" / "build-a-hello-project"
            self.assertEqual((project / "main.py").read_text(encoding="utf-8"), "print('hello')\n")
            self.assertEqual(job.status, "completed")
            self.assertIn("runtime behavior remains unverified", job.result)
            self.assertTrue(updates)
