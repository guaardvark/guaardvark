"""A bulk page job reaches its count however many batches that takes, and ends when the model does."""

import csv
import shutil
from pathlib import Path

import pytest

from backend.utils import bulk_csv_generator as bulk


@pytest.fixture
def generator(tmp_path, monkeypatch):
    from backend.config import OUTPUT_DIR  # the writer refuses a path outside it

    monkeypatch.setattr(bulk, "get_default_llm", lambda: object())
    folder = Path(OUTPUT_DIR) / tmp_path.name
    folder.mkdir(parents=True, exist_ok=True)
    yield bulk.BulkCSVGenerator(output_dir=str(folder), batch_size=2, enable_persistence=False)
    shutil.rmtree(folder, ignore_errors=True)


def _tasks(n):
    return bulk.create_tasks_from_topics([f"Topic {i}" for i in range(n)], client="Shop", project="Pages", website="example.com")


def test_more_than_twenty_batches_are_written(generator, monkeypatch):
    monkeypatch.setattr(generator, "_generate_single_content", lambda task: bulk.ContentRow(
        id=task.item_id, title=f"A page about {task.topic}", content=f"<p>{'word ' * 150}{task.topic}</p>",
        excerpt="An excerpt", category="General", tags="a, b", slug=f"page-{task.item_id}"))
    path, stats = generator.generate_bulk_csv(_tasks(60), "pages.csv")
    assert stats["generated_count"] == 60
    assert len(list(csv.reader(open(path)))) == 61


def test_a_model_that_stops_answering_ends_the_job(generator, monkeypatch):
    calls = []
    monkeypatch.setattr(generator, "_generate_single_content", lambda task: calls.append(task) and None)
    with pytest.raises(Exception):
        generator.generate_bulk_csv(_tasks(60), "pages.csv")
    assert len(calls) == bulk.MAX_FAILURES_IN_A_ROW
