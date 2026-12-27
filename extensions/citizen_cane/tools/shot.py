#!/usr/bin/env python3
"""The shot writer from the command line. Runs under Guaardvark's backend Python (transformers,
sentencepiece, safetensors).

    shot.py list                                         recipes with their uses and aspects
    shot.py check                                        the shot book and model profiles; composes every
                                                         recipe for every model and lists rule problems
    shot.py write RECIPE --model M [--idea "..."] [--aspect portrait|landscape] [--no-llm] [--llm NAME]
                  [--slots FILE.json] [--json]          one prompt
    shot.py count --model M (TEXT | --file F)           tokens as the model's pipeline counts them
    shot.py terms                                        the private source names the writer refuses (a clean
                                                         copy keeps them as digests and prints only how many)
    shot.py unload [--llm NAME]                          drop the LLM from the GPU (keep_alive 0)
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cane.shots import book, tokens, writer  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    sub.add_parser("check")
    sub.add_parser("terms")
    u = sub.add_parser("unload")
    u.add_argument("--llm", default=writer.DEFAULT_LLM)
    w = sub.add_parser("write")
    w.add_argument("recipe")
    w.add_argument("--model", required=True)
    w.add_argument("--idea", default="")
    w.add_argument("--aspect")
    w.add_argument("--no-llm", action="store_true")
    w.add_argument("--llm", default=writer.DEFAULT_LLM)
    w.add_argument("--slots", help="JSON file with subject/wardrobe/setting/action/detail")
    w.add_argument("--json", action="store_true")
    c = sub.add_parser("count")
    c.add_argument("text", nargs="?")
    c.add_argument("--model", required=True)
    c.add_argument("--file")
    args = ap.parse_args()

    if args.cmd == "list":
        for r in book.recipes():
            print(f"{r['id']:28s} {'/'.join(r['use']):13s} {'/'.join(r['aspect']):19s} {r['story']}")
        return 0
    if args.cmd == "terms":
        kept = book.sealed()
        if kept is None:
            print("\n".join(book.leak_terms()))
        else:
            print(f"This copy keeps its {kept} source names as digests only: the writer refuses a prompt that "
                  "mentions one, and they cannot be listed.")
        return 0
    if args.cmd == "unload":
        writer.unload(args.llm)
        return 0
    if args.cmd == "check":
        problems = book.check_book()
        for r in book.recipes():
            for mid in book.load_models():
                aspect = r["aspect"][0]
                text = writer.compose(r, r["defaults"], mid, aspect)
                tokens, probs, _ = writer.check(text, mid)
                problems += [f"{r['id']} composed for {mid}: {p}" for p in probs]
        for p in problems:
            print(p)
        print(f"{len(book.recipes())} recipes, {len(problems)} problems")
        return 1 if problems else 0
    if args.cmd == "count":
        text = Path(args.file).read_text(encoding="utf-8") if args.file else (args.text or sys.stdin.read())
        profile = book.model(args.model)
        n = writer.count_tokens(profile["tokenizer"], text)
        print(json.dumps({"model": args.model, "tokens": n, "limit": profile.get("limit"),
                          "budget": writer.budget_for(profile)}))
        return 0
    if args.cmd == "write":
        slots = json.loads(Path(args.slots).read_text(encoding="utf-8")) if args.slots else None
        shot = writer.write(args.idea, args.recipe, args.model, args.aspect, use_llm=not args.no_llm,
                            llm=args.llm, slots=slots)
        if args.json:
            print(json.dumps(shot.to_dict(), indent=2, ensure_ascii=False))
        else:
            print(shot.prompt)
            print(f"\n[{shot.model} | {shot.tokens} tokens | limit {shot.limit} | budget {shot.budget} | "
                  f"target {shot.target[0]}-{shot.target[1]} | {shot.method}]", file=sys.stderr)
            for p in shot.problems:
                print(f"PROBLEM: {p}", file=sys.stderr)
            for wn in shot.warnings:
                print(f"warning: {wn}", file=sys.stderr)
        return 0 if shot.clean else 2
    return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except tokens.NotSet as e:   # counting needs a model's tokenizer; the message names the variable to set
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)
