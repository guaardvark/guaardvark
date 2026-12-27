"""scripts/check_fakes.py: what it refuses, what it leaves alone, and the hook around it."""
import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("check_fakes", ROOT / "scripts" / "check_fakes.py")
check_fakes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_fakes)


def rules(path, text, added=None):
    return [rule for _line, rule, _source in check_fakes.scan(path, text, added)]


FAKES = [
    ("frontend/src/A.jsx", "<Button onClick={() => {}}>Export</Button>", "empty-handler"),
    ("frontend/src/A.jsx", "<Button\n  onClick={(e) => {\n    // later\n    console.log('export', e);\n  }}\n>Export</Button>", "empty-handler"),
    ("frontend/src/A.jsx", "<Switch onChange={() => undefined} />", "empty-handler"),
    ("frontend/src/A.jsx", "const copy = () => showMessage('File copy is not yet implemented', 'info');", "not-built"),
    ("frontend/src/A.jsx", "setInterval(() => { setProgress((p) => Math.min(p + 5, 95)); }, 300);", "fake-progress"),
    ("frontend/src/A.jsx", "setProgress(Math.random() * 100);", "fake-progress"),
    ("frontend/src/A.js", "const confidence = 0.8 + Math.random() * 0.2;", "random-result"),
    ("frontend/src/A.js", "try { await save(); } catch (e) { console.error(e); return { success: true }; }", "failure-as-success"),
    ("frontend/src/A.jsx", "const mockJob = {\n  id: 1,\n};", "made-up-result"),
    ("mobile/android/app/src/main/A.kt", "AssistChip(onClick = {}, label = { Text(\"Backend\") })", "empty-handler"),
    ("backend/api/a.py", "@bp.route('/x', methods=['POST'])\ndef x():\n    \"\"\"Start it.\"\"\"\n    logger.info('x')\n    return jsonify({'success': True})\n", "empty-success"),
    ("backend/tools/a.py", "class T(BaseTool):\n    def execute(self, **kw):\n        return ToolResult(success=True, output='done')\n", "empty-success"),
    ("backend/api/a.py", "def x():\n    try:\n        go()\n    except Exception as e:\n        logger.error(e)\n        return {'success': True}\n", "failure-as-success"),
    ("backend/services/a.py", "for p in range(0, 101, 10):\n    time.sleep(0.2)\n    emit_progress(p)\n", "fake-progress"),
    ("backend/services/a.py", "row = {'confidence': random.uniform(0.8, 0.99)}\n", "random-result"),
    ("backend/services/a.py", "dummy_rows = [{'id': 1}]\n", "made-up-result"),
    ("backend/api/a.py", "def x():\n    # For now, return a placeholder response\n    return jsonify(status='success', id=1)\n", "says-so-itself"),
]


@pytest.mark.parametrize("path,text,rule", FAKES)
def test_refuses(path, text, rule):
    assert rules(path, text) == [rule]


HONEST = [
    ("frontend/src/A.jsx", "<Button onClick={() => save()}>Save</Button>"),
    ("frontend/src/A.jsx", "<Box onClick={(e) => e.stopPropagation()} />"),
    ("frontend/src/A.jsx", "<Checkbox readOnly checked={on} onChange={() => {}} />"),
    ("frontend/src/A.jsx", "<Button disabled onClick={() => {}}>Export</Button>"),
    ("frontend/src/A.jsx", "<Dialog onClose={() => {}} />"),
    ("frontend/src/A.jsx", "// a stale onClick={() => {}} is refused by the hook"),
    ("frontend/src/A.jsx", "setInterval(() => { load().then((r) => setProgress(r.progress)); }, 1000);"),
    ("frontend/src/A.jsx", "const id = `n${Math.random()}`; const seed = Math.floor(Math.random() * 1e9);"),
    ("frontend/src/A.jsx", "const fakeEvent = { preventDefault: () => {} };"),
    ("frontend/src/A.test.jsx", "const mockJob = { id: 1 }; <Button onClick={() => {}} />"),
    ("backend/tests/test_a.py", "fake_rows = [{'id': 1}]\n"),
    ("backend/api/a.py", "@bp.route('/health', methods=['GET'])\ndef health():\n    return jsonify({'success': True})\n"),
    ("backend/api/a.py", "@bp.route('/x', methods=['POST'])\ndef x():\n    start_job()\n    return jsonify({'success': True})\n"),
    ("backend/api/a.py", "def x():\n    try:\n        go()\n    except Exception as e:\n        return success_response({'available': False, 'error': str(e)})\n"),
    ("backend/api/a.py", "def x():\n    try:\n        os.remove(p)\n    except FileNotFoundError:\n        return {'success': True}\n"),
    ("backend/services/a.py", "delay = base * random.uniform(0.5, 1.5)\n"),
    ("backend/services/a.py", "def broken(:\n"),
]


@pytest.mark.parametrize("path,text", HONEST)
def test_leaves_alone(path, text):
    assert rules(path, text) == []


@pytest.mark.parametrize("calls", ["\tconsole.a()" * 2000, "console.a(" + ")console.a(" * 2000, "console.a()" + " " * 2000])
def test_a_long_run_of_console_calls_is_read_quickly(calls):
    code = (
        "import importlib.util, sys\n"
        "spec = importlib.util.spec_from_file_location('c', sys.argv[1])\n"
        "c = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(c)\n"
        "calls = sys.stdin.read()\n"
        "assert not c.JS_EMPTY.match('() => {' + calls + 'x')\n"
        "assert not c.JS_EMPTY.match('function () {' + calls + 'x')\n"
        "assert not c.JS_CATCH_BODY.match(calls + 'x')\n"
    )
    subprocess.run([sys.executable, "-c", code, check_fakes.__file__], input=calls, text=True, check=True, timeout=20)


def test_only_added_lines_count():
    text = "const a = 1;\n<Button onClick={() => {}}>Export</Button>\n"
    assert rules("frontend/src/A.jsx", text, {1}) == []
    assert rules("frontend/src/A.jsx", text, {2}) == ["empty-handler"]


def test_a_reason_lets_it_through_and_an_empty_one_does_not():
    control = "<Checkbox onChange={() => {}} />\n"
    assert rules("frontend/src/A.jsx", "// not-a-fake: the row handles the click\n" + control) == []
    assert rules("frontend/src/A.jsx", "// not-a-fake:\n" + control) == ["empty-handler"]


# ── The hook, in a scratch repository ─────────────────────────────────────────

def _git(cwd, *args, check=True):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
    done = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True)
    assert not check or done.returncode == 0, done.stdout + done.stderr
    return done


@pytest.fixture
def repo(tmp_path):
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "commit.gpgsign", "false")
    (tmp_path / "scripts").mkdir()
    for name in ("pre-commit", "check_portable.sh", "check_fakes.py"):
        shutil.copy2(ROOT / "scripts" / name, tmp_path / "scripts" / name)
    hook = tmp_path / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.symlink_to("../../scripts/pre-commit")
    (tmp_path / "Old.jsx").write_text("<Button onClick={() => {}}>Old</Button>\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base", "--no-verify")
    return tmp_path


def _commit(repo, name, text):
    (repo / name).write_text(text)
    _git(repo, "add", "-A")
    return _git(repo, "commit", "-q", "-m", "change", check=False)


def test_hook_refuses_a_fake_and_names_the_line(repo):
    done = _commit(repo, "New.jsx", "const a = 1;\n<Button onClick={() => {}}>Export</Button>\n")
    assert done.returncode != 0
    assert "New.jsx:2 [empty-handler]" in done.stdout + done.stderr


def test_hook_passes_honest_work_beside_an_old_fake(repo):
    assert _commit(repo, "Old.jsx", "<Button onClick={() => {}}>Old</Button>\n<Button onClick={save}>Save</Button>\n").returncode == 0


@pytest.mark.parametrize("script", [None, "raise SystemExit(1)\n", "this is not python\n"])
def test_a_missing_or_broken_check_never_stops_a_commit(repo, script):
    path = repo / "scripts" / "check_fakes.py"
    path.unlink() if script is None else path.write_text(script)
    assert _commit(repo, "New.jsx", "<Button onClick={() => {}}>Export</Button>\n").returncode == 0
