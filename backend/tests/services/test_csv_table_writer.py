"""Tables written a few rows at a time (backend/services/csv_table_writer.py)."""

import csv
import re

from backend.services.csv_table_writer import LENGTH_TRIES, MAX_FAILED_PARTS, least_words, write_table
from backend.tools.generation_tools import _csv_table


class Model:
    """Answers each part with the rows it was asked for, or with ``answers`` first."""

    def __init__(self, *answers, words=12, ideas=()):
        self.ideas = list(ideas)
        self.idea_prompts = []
        self.answers = list(answers)
        self.words = words
        self.prompts = []
        self.made = 0

    def __call__(self, prompt, most_chars):
        if "Do not write the table" in prompt:
            self.idea_prompts.append(prompt)
            return self.ideas.pop(0) if self.ideas else ""
        self.prompts.append(prompt)
        if self.answers:
            answer = self.answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            if answer is not None:
                return answer
        asked = re.search(r"exactly (\d+) rows|Number of Rows: (\d+)", prompt)
        n = int(asked.group(1) or asked.group(2))
        rows = [f'{self.made + i},"{" ".join(f"w{self.made + i}" for _ in range(self.words))}"' for i in range(n)]
        self.made += n
        return "\n".join((["n,text"] if "Write no header row" not in prompt else []) + rows)


def _write(tmp_path, model, row_count, description="Write 100 things", **more):
    path = tmp_path / "csv" / "t.csv"
    table = write_table(model, _csv_table, str(path), description=description, filename="t.csv",
                        row_count=row_count, sleep=lambda s: None, **more)
    return table, (list(csv.reader(path.open())) if path.exists() else None)


def test_a_long_table_has_every_row_once_under_one_header(tmp_path):
    model = Model()
    table, rows = _write(tmp_path, model, 1234)
    assert rows[0] == ["n", "text"]
    assert [int(r[0]) for r in rows[1:]] == list(range(1234))
    assert table.problem is None and len(model.prompts) > 20


def test_parts_are_small_when_the_rows_are_long(tmp_path):
    model = Model(words=300)
    _write(tmp_path, model, 30)
    asked = [int(re.search(r"exactly (\d+) rows", p).group(1)) for p in model.prompts]
    assert asked[0] == 10 and max(asked[1:]) < 10


def test_a_failed_call_is_asked_again_for_fewer_rows(tmp_path):
    model = Model(None, TimeoutError("timed out"))
    _table, rows = _write(tmp_path, model, 25)
    assert len(rows) == 26


def test_a_model_that_stops_answering_keeps_the_rows_it_wrote(tmp_path):
    model = Model(None, *[ConnectionError("refused")] * MAX_FAILED_PARTS)
    table, rows = _write(tmp_path, model, 100)
    assert len(table.rows) == 10 and len(rows) == 11
    assert "refused" in table.problem


def test_rows_already_there_and_a_second_header_are_left_out(tmp_path):
    first = "n,text\n" + "\n".join(f"{i},a sentence long enough to count {i}" for i in range(10))
    again = "n,text\n3,a sentence long enough to count 3\n10,a sentence long enough to count 10"
    _table, rows = _write(tmp_path, Model(first, again), 11)
    assert [r[0] for r in rows[1:]] == [str(i) for i in range(11)]


def test_stop_ends_after_the_part_in_progress(tmp_path):
    seen = []
    table, rows = _write(tmp_path, Model(), 500, progress=lambda done, total: seen.append(done),
                         stopped=lambda: len(seen) >= 2)
    assert table.stopped and len(rows) - 1 == seen[-1] < 500


def test_without_headers_no_row_is_taken_for_one(tmp_path):
    table, rows = _write(tmp_path, Model("0,zero zero zero zero zero\n1,one one one one one one"), 2, headers=False)
    assert table.columns is None and len(rows) == 2


def test_a_near_copy_of_an_earlier_row_is_left_out(tmp_path):
    text = " ".join(f"word{i}" for i in range(40))
    other = " ".join(f"else{i}" for i in range(40))
    model = Model(f"text\n{text} one", f"{text} two\n{other}")
    _table, rows = _write(tmp_path, model, 2)
    assert [r[0] for r in rows[1:]] == [f"{text} one", other]


def test_earlier_rows_are_shown_as_they_were_written(tmp_path):
    model = Model("who\n" + "\n".join(f"SANTA number {i}" for i in range(10)))
    _write(tmp_path, model, 12)
    assert "SANTA number 9" in model.prompts[1]


def test_the_least_length_is_read_from_the_description():
    assert least_words("Write 100 prompts of at least 200 words each") == 200
    assert least_words("150+ words per row") == 150
    assert least_words("a minimum of 80 words") == 80
    assert least_words("100 prompts of about 200 words, at least 5 colors") == 0


def test_a_row_under_the_least_length_is_asked_for_again(tmp_path):
    def text(n, tag):
        return " ".join(f"{tag}{i}" for i in range(n))

    model = Model(f"text\n{text(30, 'a')}", f"text\n{text(60, 'b')}")
    table, rows = _write(tmp_path, model, 1, description="one text of at least 50 words")
    assert len(rows[1][0].split()) == 60 and table.under_length == 0
    assert "only 30 words" in model.prompts[1]


def test_a_model_that_cannot_write_that_much_still_fills_the_table(tmp_path):
    model = Model(*[f"text\n{' '.join(f't{n}w{i}' for i in range(30))}" for n in range(LENGTH_TRIES + 1)])
    table, rows = _write(tmp_path, model, 1, description="one text of at least 50 words")
    assert len(rows) == 2 and table.under_length == 1


def test_long_texts_are_written_from_a_list_of_ideas(tmp_path):
    ideas = "Here you go:\n1. The duck paints Santa's sleigh orange overnight\n2. Reindeer opens a snow cone stand downtown\n" \
            "- Elf teaches penguins ballroom dancing lessons\n3. The duck paints Santa's sleigh orange overnight"
    model = Model(words=60, ideas=[ideas])
    table, _rows = _write(tmp_path, model, 3, description="stories of at least 50 words")
    asked = "\n".join(model.prompts)
    assert asked.count("sleigh orange") == 1 and "snow cone" in asked and "penguins" in asked and "Here you go" not in asked
    assert len(table.rows) == 3


def test_short_rows_need_no_ideas(tmp_path):
    model = Model()
    _write(tmp_path, model, 60)
    assert model.idea_prompts == []


def test_rows_set_apart_by_blank_lines_or_loosely_quoted_are_all_read(tmp_path):
    first = "text\n\n\"The duck, grumpy, skates\"\n\n\"The elf, tiny, sings\"\n"
    loose = "\"They play \"Red Light\", badly\"\n\"Santa, round, rolls downhill\""
    _table, rows = _write(tmp_path, Model(first, loose), 4)
    assert [r[0] for r in rows[1:]] == ["The duck, grumpy, skates", "The elf, tiny, sings",
                                        'They play "Red Light", badly', "Santa, round, rolls downhill"]


def test_earlier_rows_are_shown_with_their_commas(tmp_path):
    model = Model(words=2)
    _write(tmp_path, model, 12)
    assert "9,w9 w9" in model.prompts[1]


def test_rows_with_other_columns_are_left_out_and_the_rest_kept(tmp_path):
    first = "name,price\n" + "\n".join(f"tool {i},{i}" for i in range(10))
    mixed = "hammer drill\nclaw hammer,12\nsaw,9,extra\nlevel,7"
    _table, rows = _write(tmp_path, Model(first, mixed), 12)
    assert rows[-2:] == [["claw hammer", "12"], ["level", "7"]]


def test_one_column_rows_lose_their_stray_quotation_marks(tmp_path):
    reply = '"The duck skates.","\n""Santa, round, rolls."",\n"The elf sings ""Noel"" twice"'
    _table, rows = _write(tmp_path, Model("text\nfirst one\nsecond one", reply), 5)
    assert [r[0] for r in rows[3:]] == ["The duck skates.", "Santa, round, rolls.", 'The elf sings "Noel" twice']


def test_one_column_rows_run_together_on_a_line_are_parted(tmp_path):
    reply = '"The duck waits.",","The \\"slow\\" elf, tired, naps.","Santa rolls."'.replace('\\\\"', '"').replace('\\"', '"')
    _table, rows = _write(tmp_path, Model("text\nfirst one\nsecond one", reply), 5)
    assert [r[0] for r in rows[3:]] == ["The duck waits.", 'The "slow" elf, tired, naps.', "Santa rolls."]


def test_a_long_table_of_names_gets_new_names_before_its_rows(tmp_path):
    class Shop(Model):
        def __call__(self, prompt, most_chars):
            if "Do not write the table" in prompt:
                self.idea_prompts.append(prompt)
                n = len(self.idea_prompts)
                return "" if n > 2 else "\n".join(f"{i}. Tool {chr(65 + n)}{chr(65 + i % 26)}{chr(65 + i // 26)}" for i in range(50))
            self.prompts.append(prompt)
            given = prompt.partition("with it as the first column:\n")[2].partition("\n\n")[0]
            names = given.split("\n") if given else [f"Hammer {chr(65 + i)}" for i in range(10)]
            return "\n".join(([] if given else ["name,price"]) + [f"{name},5" for name in names])

    table, rows = _write(tmp_path, Shop(), 100)
    assert len(table.rows) == 100
    assert len({row[0] for row in rows[1:]}) == 100
