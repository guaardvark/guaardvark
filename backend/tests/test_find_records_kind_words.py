"""find_records when the model names a kind of record ("projects") where a record's name goes."""
import pytest
from flask import Flask

from backend.models import Client, Project, db
from backend.tools.records_tools import FindRecordsTool, _kind_named, asks_for_records


@pytest.fixture
def records():
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite:///:memory:", SQLALCHEMY_TRACK_MODIFICATIONS=False)
    db.init_app(app)
    with app.app_context():
        db.create_all()
        yield FindRecordsTool()
        db.session.remove()


def _add(*rows):
    db.session.add_all(rows)
    db.session.commit()


@pytest.mark.parametrize("name, kind", [
    ("projects", "projects"), ("My Projects", "projects"), ("all of my clients", "clients"), ("film crew", "productions"),
    ("Drug Commercial", None), ("", None), (None, None),
])
def test_kind_words(name, kind):
    assert _kind_named(name) == kind


@pytest.mark.parametrize("args", [{"name": "projects"}, {"name": "my projects"}, {"kind": "projects", "name": "projects"}])
def test_projects_as_a_name_lists_the_projects(records, args):
    _add(Project(name="Maple Street"), Project(name="Kitchen"))
    out = records.execute(**args).output
    assert "2 found" in out and "Maple Street" in out and "Kitchen" in out


def test_no_projects_is_said_plainly(records):
    out = records.execute(name="projects").output
    assert out.startswith("No projects in Guaardvark.") and "find_files" not in out


def test_a_record_really_called_that_is_still_found(records):
    _add(Client(name="Projects Unlimited"))
    assert "clients (1)" in records.execute(name="projects").output


def test_a_name_that_matches_nothing_says_how_many_there_are(records):
    _add(Project(name="Maple Street"))
    out = records.execute(kind="projects", name="Guaardvark").output
    assert "No projects matching 'Guaardvark'" in out and "1 projects in all" in out


def test_a_kind_word_with_another_kind_stays_a_name(records):
    _add(Client(name="Projects Unlimited"))
    assert "Projects Unlimited" in records.execute(kind="clients", name="projects").output


@pytest.mark.parametrize("text", [
    "How many projects do I have in Guaardvark?", "List my clients", "show me all of my notes", "How many videos do we have?",
    "Which projects have I created?", "Do I have any notes?", "how many of my documents are indexed", "How many images are there in Guaardvark?",
])
def test_questions_about_the_users_records(text):
    from backend.services.self_analysis import about_self
    assert asks_for_records(text) and not about_self(text)


@pytest.mark.parametrize("text", [
    "How does Guaardvark store projects?", "How do I delete a project in Guaardvark?", "What do my documents say about the warranty?",
    "Make a video of my dog", "How many plugins does Guaardvark have?", "What projects would suit a beginner woodworker?",
    "List three clients Frank Lloyd Wright worked for", "Show me how to write a project plan",
])
def test_other_questions_are_not(text):
    assert not asks_for_records(text)
