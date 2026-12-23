#!/usr/bin/env python3
"""Checks a release bundle before it goes to Google Play, with Google's Android CLI (`android analyze`).

Usage: tools/check_release.py NEW.aab [--previous OLD.aab] [--expect-permission-change]

Fails when the bundle is not the app or not signed, its versionName is not the one in
app/build.gradle.kts, R8 did not shrink and rename it in full mode, or its resources were not shrunk. With the last uploaded
bundle as --previous it also fails when the versionCode is not newer, when a permission was added or
removed (pass --expect-permission-change when that was the point; Play may ask for a declaration),
and when shrinking fell by more than a tenth or the code grew by more than a tenth.

It reads the bundle and does not run it: a release still has to be installed and opened on a phone
before it is uploaded. Get the CLI from https://developer.android.com/tools/agents/android-cli; it is
run with --no-metrics. The first run downloads its analyzer.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

PACKAGE = "com.guaardvark.mobile"
GRADLE = Path(__file__).resolve().parent.parent / "app" / "build.gradle.kts"


def signed(bundle: Path) -> bool:
    """True when the bundle carries a signature. Whose key it is, Play checks."""
    with zipfile.ZipFile(bundle) as z:
        return any(re.fullmatch(r"META-INF/[^/]+\.(RSA|DSA|EC)", n) for n in z.namelist())


def analyze(bundle: Path) -> dict:
    if not bundle.is_file():
        sys.exit(f"No such file: {bundle}")
    if bundle.suffix != ".aab":
        sys.exit(f"{bundle.name} is not a release bundle (.aab), the file Google Play takes")
    if not shutil.which("android"):
        sys.exit("The Android CLI (`android`) is not installed: https://developer.android.com/tools/agents/android-cli")
    run = subprocess.run(["android", "--no-metrics", "analyze", "--format=json", str(bundle)], capture_output=True, text=True)
    try:
        # A first run prints its download progress before the JSON.
        result = json.loads(run.stdout[run.stdout.index("{"):])["results"][0]
        info = result["basic"]["appInfo"]
        opt = result["optimization"]["bundleAnalysisResult"]
        marker = opt.get("r8DexMarkerMetadata", {})
        r8 = opt.get("r8Json", {})
        permissions = result["permissions"]
        if permissions.get("error"):
            sys.exit(f"android analyze could not read the permissions of {bundle}: {permissions.get('errorMessage')}")
        return {
            "signed": signed(bundle), "package": info["packageName"], "name": info["versionName"], "code": int(info["versionCode"]),
            "r8": bool(marker.get("r8Enabled") and marker.get("fullModeEnabled")),
            "resources": r8.get("resourceOptimizationStatus", "").endswith("_OPTIMIZED"),
            "shrunk": r8.get("stats", {}).get("shrinkingRatio", 0.0),
            "renamed": r8.get("stats", {}).get("obfuscationRatio", 0.0),
            "dex": int(opt["uncompressedDexSizeBytes"]),
            "permissions": {(p["name"], p.get("maxSdkVersion")) for p in permissions["declared"]},
        }
    except (ValueError, KeyError, IndexError) as e:
        sys.exit(f"android analyze gave no usable answer for {bundle} (exit {run.returncode}, {e!r}):\n{run.stderr or run.stdout}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Checks a release bundle before it goes to Google Play.")
    ap.add_argument("bundle", type=Path)
    ap.add_argument("--previous", type=Path, help="the last bundle uploaded to Play")
    ap.add_argument("--expect-permission-change", action="store_true")
    args = ap.parse_args()

    new = analyze(args.bundle)
    wanted = re.search(r'^\s*versionName = "([^"]+)"', GRADLE.read_text(), re.M).group(1)
    problems = []

    def check(ok: bool, text: str) -> None:
        print(f"{'ok  ' if ok else 'FAIL'}  {text}")
        if not ok:
            problems.append(text)

    check(new["package"] == PACKAGE, f"package {new['package']}")
    check(new["name"] == wanted, f"versionName {new['name']} (app/build.gradle.kts says {wanted}), versionCode {new['code']}")
    check(new["signed"], "signed" if new["signed"] else "not signed: no upload key was found when it was built")
    check(new["r8"], "R8 ran in full mode")
    check(new["resources"], "resources shrunk")
    check(new["shrunk"] > 0 and new["renamed"] > 0, f"code open to shrinking {new['shrunk']:.1%}, to renaming {new['renamed']:.1%}; {new['dex'] / 1e6:.1f} MB of code")
    print(f"      {len(new['permissions'])} permissions")

    if args.previous:
        old = analyze(args.previous)
        check(new["code"] > old["code"], f"versionCode {new['code']} is newer than {old['code']} ({old['name']})")
        changed = [f"{sign}{name}{f' (up to API {top})' if top else ''}" for sign, names in
                   (("+", new["permissions"] - old["permissions"]), ("-", old["permissions"] - new["permissions"]))
                   for name, top in sorted(names, key=str)]
        check(not changed or args.expect_permission_change, "permissions " + (", ".join(changed) if changed else "unchanged"))
        check(new["shrunk"] >= old["shrunk"] * 0.9, f"shrinking was {old['shrunk']:.1%}")
        check(new["dex"] <= old["dex"] * 1.1, f"code was {old['dex'] / 1e6:.1f} MB")
    else:
        print("      no --previous bundle given: version order, permission changes and growth not compared")

    print(f"\n{len(problems)} problem(s): do not upload." if problems else "\nThe bundle is in order. Next: install it on a phone and open it.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
