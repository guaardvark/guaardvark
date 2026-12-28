"""How the System Mapper reads Kotlin: declarations, imports by name, a
package's own names, entry points from the Android manifest, and the questions
asked about them.

Small trees on disk (tmp_path is outside any git checkout, so the mapper walks
it). No backend, database, GPU or network.
"""
from pathlib import Path

import pytest

from backend.services.system_mapper import codebase_map, query, store
from backend.services.system_mapper.core import FindingKind
from backend.services.system_mapper.corpus import Corpus, is_test_path
from backend.services.system_mapper.facts import kotlin_facts_from_text

APP = "mobile/android/app/src/main/kotlin/com/example/app"
NET = "mobile/android/core/network/src/main/kotlin/com/example/net"
TESTS = "mobile/android/core/network/src/test/kotlin/com/example/net"


def _write(root: Path, rel: str, text: str = "") -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def _edges(root: Path) -> set[tuple[str, str]]:
    return {(e.src, e.dst) for e in Corpus.build(root).edges()}


def test_declarations_with_their_ranges_members_and_kdoc():
    text = (
        "package com.example.net\n"
        "\n"
        "import kotlinx.serialization.Serializable\n"
        "\n"
        "/** What one song asks for. */\n"
        "@Serializable\n"
        "data class Options(\n"
        "    val seconds: Int = 60,\n"
        ") {\n"
        "    companion object {\n"
        "        const val MAX = 240\n"
        "    }\n"
        "\n"
        "    /** The length the slider shows. */\n"
        "    fun shown(): String = \"$seconds s\" +\n"
        "        \" long\"\n"
        "}\n"
        "\n"
        "const val DEFAULT_MODEL = \"ace-step\" // fun notAFunction()\n"
        "\n"
        "fun interface Remake {\n"
        "    fun open(kind: String, doc: Int?)\n"
        "}\n"
        "\n"
        "fun <T> List<T>.second(): T {\n"
        "    fun helper(x: Int) = x + 1\n"
        "    val s = \"\"\"class Fake { fun inString() }\"\"\"\n"
        "    return this[helper(0)]\n"
        "}\n"
    )
    f = kotlin_facts_from_text(text)
    assert f["package"] == "com.example.net"
    defs = {d["qualname"]: d for d in f["defs"]}
    assert defs["Options"]["kind"] == "class" and (defs["Options"]["line"], defs["Options"]["end"]) == (7, 17)
    assert defs["Options"]["doc"] == "What one song asks for."
    assert (defs["Options.Companion"]["line"], defs["Options.Companion"]["end"]) == (10, 12)
    assert (defs["Options.shown"]["line"], defs["Options.shown"]["end"]) == (15, 16)
    assert defs["Options.shown"]["doc"] == "The length the slider shows."
    assert defs["Remake"]["kind"] == "interface" and "Remake.open" in defs
    assert defs["second"]["kind"] == "function"
    # Nothing from a comment or a string, and no local function or member property.
    assert not {"notAFunction", "Fake", "inString", "helper", "second.helper", "Options.seconds"} & set(defs)
    assert set(f["top"]) == {"Options", "DEFAULT_MODEL", "Remake", "second"}
    # A call to a function declared inside the function does not resolve by name.
    assert [3 for _line, caller, callee in f["calls"] if caller == "second" and callee == "?.helper"]


def test_imports_by_name_star_imports_own_package_and_qualified_names(tmp_path):
    _write(tmp_path, f"{NET}/Api.kt", "package com.example.net\n\nfun soundRequest() = 1\nclass GxClient\n")
    _write(tmp_path, f"{NET}/Library.kt", "package com.example.net\n\nclass FileDto\n")
    _write(tmp_path, f"{NET}/Media.kt", "package com.example.net\n\nfun documentIdOf() = 2\n")
    _write(tmp_path, f"{APP}/ui/Remake.kt", "package com.example.app.ui\n\nfun interface Remake { fun open() }\n")
    _write(tmp_path, f"{APP}/ui/Screen.kt",
           "package com.example.app.ui\n\n"
           "import com.example.net.soundRequest\n"
           "import com.example.net.FileDto as Doc\n"
           "import kotlinx.coroutines.flow.first\n\n"
           "fun screen(r: Remake, d: Doc) = soundRequest() + com.example.net.documentIdOf()\n")
    _write(tmp_path, f"{APP}/ui/Star.kt", "package com.example.app.ui\n\nimport com.example.net.*\n\nfun star() = 3\n")
    edges = _edges(tmp_path)
    screen = f"{APP}/ui/Screen.kt"
    assert (screen, f"{NET}/Api.kt") in edges                 # import of a function
    assert (screen, f"{NET}/Library.kt") in edges             # import with an alias
    assert (screen, f"{APP}/ui/Remake.kt") in edges           # same package, no import
    assert (screen, f"{NET}/Media.kt") in edges               # fully qualified in the code
    assert {(f"{APP}/ui/Star.kt", f"{NET}/{n}.kt") for n in ("Api", "Library", "Media")} <= edges
    corpus = Corpus.build(tmp_path)
    binds = corpus.bindings(screen)
    assert binds["soundRequest"] == (f"{NET}/Api.kt", "soundRequest")
    assert binds["Doc"] == (f"{NET}/Library.kt", "FileDto")
    assert binds["Remake"] == (f"{APP}/ui/Remake.kt", "Remake")
    assert corpus.js_files() == []


def test_kotlin_tests_and_manifest_entries(tmp_path):
    assert is_test_path(f"{TESTS}/ApiTest.kt")
    assert is_test_path("mobile/android/app/src/androidTest/kotlin/com/example/app/FlowTest.kt")
    assert not is_test_path(f"{APP}/MainActivity.kt")
    _write(tmp_path, "mobile/android/app/src/main/AndroidManifest.xml",
           '<manifest><application android:name=".App">'
           '<activity android:name=".MainActivity" /></application></manifest>\n')
    _write(tmp_path, f"{APP}/MainActivity.kt", "package com.example.app\n\nclass MainActivity\n")
    _write(tmp_path, f"{APP}/App.kt", "package com.example.app\n\nclass App\n")
    entries = Corpus.build(tmp_path).entry_points()
    assert entries[f"{APP}/MainActivity.kt"] == ["mobile/android/app/src/main/AndroidManifest.xml"]
    assert f"{APP}/App.kt" in entries


def test_files_of_a_package_using_each_other_are_no_import_cycle(tmp_path):
    _write(tmp_path, f"{APP}/ui/A.kt", "package com.example.app.ui\n\nclass A { val b = B() }\n")
    _write(tmp_path, f"{APP}/ui/B.kt", "package com.example.app.ui\n\nclass B { val a: A? = null }\n")
    smap = codebase_map(tmp_path)
    assert (f"{APP}/ui/A.kt", f"{APP}/ui/B.kt") in _edges(tmp_path)
    assert not [f for f in smap.findings if f.kind == FindingKind.IMPORT_CYCLE]
    assert smap.node_meta[f"{APP}/ui/A.kt"]["lang"] == "kt"
    # In use all the same: only a file nothing refers to is dormant.
    assert smap.node_meta[f"{APP}/ui/A.kt"]["lifecycle"] == "active"
    assert smap.node_meta[f"{APP}/ui/A.kt"]["importers"] == 1


@pytest.fixture
def mapped(tmp_path, monkeypatch):
    monkeypatch.setenv("GUAARDVARK_STORAGE_DIR", str(tmp_path / "storage"))
    root = tmp_path / "checkout"
    _write(root, f"{NET}/CreateApi.kt",
           "package com.example.net\n\n"
           "/** A song made before, refilled on the form. */\n"
           "fun soundRemake(meta: Map<String, String>): String? = meta[\"lyrics\"]\n")
    _write(root, f"{APP}/create/SoundViewModel.kt",
           "package com.example.app.create\n\n"
           "import com.example.net.soundRemake\n\n"
           "class SoundViewModel {\n"
           "    fun restoreFrom(meta: Map<String, String>) {\n"
           "        soundRemake(meta)\n"
           "        file.open()\n"
           "    }\n"
           "}\n")
    _write(root, f"{TESTS}/CreateApiTest.kt",
           "package com.example.net\n\nclass CreateApiTest {\n    fun remakes() { soundRemake(emptyMap()) }\n}\n")
    _write(root, "backend/__init__.py")
    _write(root, "backend/files.py", "def read(p):\n    return open(p).read()\n")
    snapshot = store.build(root)
    index = store.load_index(root, snapshot)
    assert index is not None
    return root, snapshot, index


def _ask(mapped, mode, q):
    root, snapshot, index = mapped
    return query.answer(root, snapshot, index, mode, q)


def test_symbol_resolves_kotlin_callers_through_imports(mapped):
    text = _ask(mapped, "symbol", "soundRemake")
    assert f"{NET}/CreateApi.kt:4" in text
    assert f"{APP}/create/SoundViewModel.kt:7 in SoundViewModel.restoreFrom()" in text


def test_impact_lists_kotlin_dependents_and_their_tests(mapped):
    text = _ask(mapped, "impact", f"{NET}/CreateApi.kt")
    assert "Kotlin" in text
    assert f"{APP}/create/SoundViewModel.kt" in text
    assert f"{TESTS}/CreateApiTest.kt" in text


def test_name_only_matches_stay_in_the_definitions_language(mapped):
    root, snapshot, index = mapped
    _write(root, f"{APP}/ui/Remake.kt", "package com.example.app.ui\n\nfun interface Remake { fun open() }\n")
    snapshot = store.build(root)
    index = store.load_index(root, snapshot)
    text = query.answer(root, snapshot, index, "symbol", "Remake.open")
    assert f"{APP}/create/SoundViewModel.kt:8" in text
    assert "backend/files.py" not in text


def test_where_keeps_the_3d_in_a_question(mapped):
    root, _snapshot, _index = mapped
    _write(root, f"{APP}/create/ImageTo3dScreen.kt", "package com.example.app.create\n\nfun ImageTo3dScreen() = 1\n")
    _write(root, f"{APP}/create/ImageScreen.kt", "package com.example.app.create\n\nfun ImageScreen() = 1\n")
    snapshot = store.build(root)
    text = query.answer(root, snapshot, store.load_index(root, snapshot), "where", "image to 3D")
    assert "3d" in text.splitlines()[0]
    assert "ImageTo3dScreen.kt" in text.split("Best files:")[1].strip().splitlines()[0]
