"""The runtime pass: which queue and worker process runs each Celery task, how
its code shares the GPU, the tasks a route starts, and the runtime and flow
query modes. A small synthetic tree; nothing in it is imported or run."""
from pathlib import Path

from backend.services.system_mapper import codebase_map, query
from backend.services.system_mapper.core import FindingKind


def _write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def _tree(root: Path, *, waiting=("tasks.plan",)) -> None:
    _write(root, "backend/__init__.py", "")
    _write(root, "backend/app.py", "")
    _write(root, "start_celery.sh",
           'start_worker "main" "default,health" 1 4096000\nstart_worker "training" "training" 1\nstart_beat\n')
    _write(root, "backend/services/__init__.py", "")
    _write(root, "backend/services/research_worker.py",
           "class WorkerSpec:\n    pass\n"
           'QUEUE = "research"\n'
           "RESEARCH = WorkerSpec(queue=QUEUE, hide_gpu=True, nice_increment=10, fallback_queue=None)\n"
           'RENDER = WorkerSpec(queue="render", hide_gpu=False, nice_increment=0, fallback_queue="default")\n')
    _write(root, "backend/celery_app.py",
           "from backend.services.research_worker import QUEUE as RESEARCH_QUEUE\n"
           "from backend.services.research_worker import RENDER as RENDER_WORKER\n"
           "conf = dict(task_default_queue='default', task_routes={\n"
           "    'tasks.render': {'queue': RENDER_WORKER.queue},\n"
           "    'tasks.research': {'queue': RESEARCH_QUEUE},\n"
           "    'tasks.lost': {'queue': 'nowhere'},\n"
           "    'tasks.*': {'queue': 'default'},\n"
           "})\n")
    _write(root, "backend/utils/__init__.py", "")
    _write(root, "backend/utils/gpu_check.py",
           "TASKS_THAT_SKIP_A_TURN = frozenset({'tasks.tick'})\n"
           f"TASKS_THAT_WAIT_THEIR_TURN = frozenset({set(waiting)!r})\n"
           "def gpu_reserved_reason():\n    return None\n")
    _write(root, "backend/services/gpu_resource_policy.py",
           "def gpu_session(kind, op, cross_process=False):\n    pass\n")
    _write(root, "backend/services/work.py",
           "import ollama\n"
           "from backend.services.gpu_resource_policy import gpu_session\n"
           "from backend.utils.gpu_check import gpu_reserved_reason\n\n"
           "def render_it():\n    gpu_session('video', 'x', cross_process=True)\n\n"
           "def ask_model():\n    return ollama.chat(model='m', messages=[])\n\n"
           "def list_models():\n    return ollama.list()\n\n"
           "def careful():\n    if gpu_reserved_reason():\n        return None\n    return ask_model()\n\n"
           "class Loop:\n    def __init__(self):\n        self.n = 0\n\n    def run(self):\n        return ask_model()\n")
    _write(root, "backend/tasks/__init__.py", "")
    _write(root, "backend/tasks/jobs.py",
           "from celery import shared_task\n"
           "from backend.services import work\n\n"
           "@shared_task(name='tasks.render')\ndef render():\n    work.render_it()\n\n"
           "@shared_task(name='tasks.plan')\ndef plan():\n    work.ask_model()\n\n"
           "@shared_task(name='tasks.loose')\ndef loose():\n    loop = work.Loop()\n    loop.run()\n\n"
           "@shared_task(name='tasks.careful')\ndef careful():\n    work.careful()\n\n"
           "@shared_task(name='tasks.listing')\ndef listing():\n    work.list_models()\n\n"
           "@shared_task(name='tasks.tick')\ndef tick():\n    work.ask_model()\n\n"
           "@shared_task(name='tasks.research')\ndef research():\n    pass\n\n"
           "@shared_task(name='tasks.lost')\ndef lost():\n    pass\n")
    _write(root, "backend/tasks/factory.py",
           "from backend.services import work\n\n"
           "def create_tasks(app):\n"
           "    def _put_off():\n        from backend.utils.gpu_check import gpu_reserved_reason\n        return gpu_reserved_reason()\n\n"
           "    @app.task(name='tasks.writer')\n    def writer():\n        if _put_off():\n            return\n        work.ask_model()\n\n"
           "    @app.task(name='tasks.chain')\n    def chain():\n        app.send_task('tasks.render')\n")
    _write(root, "backend/api/__init__.py", "")
    _write(root, "backend/api/jobs_api.py",
           "from flask import Blueprint\nbp = Blueprint('jobs', __name__)\n\n"
           "def _dispatch(name):\n    from backend.celery_app import celery\n    celery.send_task(name)\n\n"
           "@bp.route('/api/jobs/render', methods=['POST'])\ndef start_render():\n    return _dispatch('tasks.render')\n")


def _map(tmp_path, **kw):
    _tree(tmp_path, **kw)
    smap = codebase_map(tmp_path, with_index=True)
    return smap, {t["name"]: t for t in smap.celery_tasks}


def test_each_task_gets_its_queue_and_worker_process(tmp_path):
    smap, tasks = _map(tmp_path)
    procs = {p["name"]: p for p in smap.runtime["processes"]}
    assert set(procs) == {"backend", "main", "training", "beat", "research", "render"}
    assert procs["render"]["on_demand"] and procs["render"]["falls_back_to"] == "default"
    assert procs["research"]["hides_gpu"] and procs["research"]["nice"] == 10
    assert (tasks["tasks.render"]["queue"], tasks["tasks.render"]["process"]) == ("render", "render")
    assert (tasks["tasks.research"]["queue"], tasks["tasks.research"]["process"]) == ("research", "research")
    assert (tasks["tasks.plan"]["queue"], tasks["tasks.plan"]["process"]) == ("default", "main")


def test_a_queue_no_worker_consumes_is_a_finding(tmp_path):
    smap, tasks = _map(tmp_path)
    assert tasks["tasks.lost"]["process"] is None
    lost = [f for f in smap.findings if f.kind == FindingKind.UNCONSUMED_QUEUE]
    assert [f.evidence["key"] for f in lost] == ["tasks.lost"]


def test_gpu_claims_checks_and_model_calls_are_followed_through_calls(tmp_path):
    _smap, tasks = _map(tmp_path)
    assert tasks["tasks.render"]["gpu_claim"][-1].endswith("gpu_resource_policy.py:gpu_session")
    assert tasks["tasks.plan"]["model_call"] and tasks["tasks.plan"]["gpu_turn"] == "wait"
    assert tasks["tasks.careful"]["gpu_check"] and tasks["tasks.careful"]["model_call"]
    assert tasks["tasks.tick"]["gpu_turn"] == "skip"
    # ollama.list() reads the installed models; it runs none.
    assert tasks["tasks.listing"]["model_call"] is None
    # A method called on an object the task built.
    assert tasks["tasks.loose"]["model_call"]


def test_a_helper_nested_in_a_task_factory_counts_for_the_task_that_calls_it(tmp_path):
    _smap, tasks = _map(tmp_path)
    assert tasks["tasks.writer"]["gpu_check"] and tasks["tasks.writer"]["model_call"]
    assert tasks["tasks.chain"]["model_call"] is None
    assert tasks["tasks.chain"]["starts"] == ["tasks.render"]


def test_a_model_call_with_no_gpu_check_is_a_finding(tmp_path):
    smap, _tasks = _map(tmp_path, waiting=())
    flagged = sorted(f.evidence["key"] for f in smap.findings if f.kind == FindingKind.UNGUARDED_MODEL_CALL)
    assert flagged == ["tasks.loose", "tasks.plan"]


def test_a_route_records_the_task_it_starts_through_a_helper(tmp_path):
    smap, _tasks = _map(tmp_path)
    flow = smap.runtime["route_flows"]["POST /api/jobs/render"]
    assert flow["starts"] == ["tasks.render"] and flow["function"] == "start_render"


def test_the_runtime_and_flow_modes_draw_the_path(tmp_path):
    smap, _tasks = _map(tmp_path)
    snap, idx = smap.to_dict(), smap.index
    text = query.answer(tmp_path, snap, idx, "runtime", "")
    assert "render worker, started on demand, stops when idle" in text
    assert "Routed to a queue no worker consumes: tasks.lost" in text
    tree = query.answer(tmp_path, snap, idx, "flow", "POST /api/jobs/render")
    assert "start_render()" in tree and "tasks.render" in tree and "queue render → render worker" in tree
    assert "claims the GPU" in tree
    assert "skips its turn" in query.answer(tmp_path, snap, idx, "flow", "tasks.tick")
    assert query.parse("how does tasks.tick run") == ("flow", "tasks.tick")


def test_a_tree_without_the_celery_setup_has_no_runtime(tmp_path):
    _write(tmp_path, "pkg/mod.py", "def f():\n    return 1\n")
    smap = codebase_map(tmp_path, with_index=True)
    assert smap.runtime == {}
    assert "no runtime section" in query.answer(tmp_path, smap.to_dict(), smap.index, "runtime", "")
