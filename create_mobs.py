#!/usr/bin/env python3
"""Batch-create MobCreator mobs from a spec group.

Reads tools/rafa_mobs/mob_specs/<group>.json and drives
addons/mobcreator/tools/create_mob_from_json.gd headlessly once per entry.

    python3 tools/rafa_mobs/create_mobs.py --group <group> [--mob NAME]... [--dry-run] [--force]

Markers:
    RAFA_MOBS_CREATE: DRY_RUN (<n> mobs)
    RAFA_MOBS_CREATE: PASS (<n> mobs)
    RAFA_MOBS_CREATE: FAIL <mob>: <reason>
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SPECS_DIR = Path(__file__).resolve().parent / "mob_specs"
RUNNER = "res://addons/mobcreator/tools/create_mob_from_json.gd"
PASS_MARKER = "MOBCREATOR_CREATE_FROM_JSON_PASS"
FAIL_MARKER = "MOBCREATOR_CREATE_FROM_JSON_FAIL"
TIMEOUT_SECONDS = 240


def _fail(subject: str, reason: str) -> int:
    print(f"RAFA_MOBS_CREATE: FAIL {subject}: {reason}", file=sys.stderr)
    return 1


def _load_group(group: str) -> tuple[list[dict], str | None]:
    spec_path = SPECS_DIR / f"{group}.json"
    try:
        data = json.loads(spec_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return [], f"unknown group (missing {spec_path})"
    except json.JSONDecodeError as exc:
        return [], f"invalid JSON ({exc})"
    mobs = data.get("mobs") if isinstance(data, dict) else None
    if not isinstance(mobs, list) or not mobs:
        return [], "spec file must contain a non-empty 'mobs' array"
    return [mob for mob in mobs if isinstance(mob, dict)], None


def _select_mobs(mobs: list[dict], requested: list[str]) -> tuple[list[dict], str | None]:
    if not requested:
        return mobs, None
    wanted = set(requested)
    known = {str(mob.get("name", "")) for mob in mobs}
    missing = wanted - known
    if missing:
        return [], "unknown mob(s): " + ", ".join(sorted(missing))
    return [mob for mob in mobs if str(mob.get("name", "")) in wanted], None


def _godot_binary() -> str | None:
    return shutil.which(os.environ.get("GODOT_BIN", "") or "godot")


def _create_one(godot: str, mob: dict) -> tuple[bool, str, str]:
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as handle:
        json.dump(mob, handle, indent=2)
        temp_path = handle.name
    try:
        completed = subprocess.run(
            [
                godot,
                "--headless",
                "--editor",
                "--path",
                str(REPO_ROOT),
                "--script",
                RUNNER,
                "--",
                f"--spec={temp_path}",
            ],
            capture_output=True,
            text=True,
            timeout=TIMEOUT_SECONDS,
            cwd=REPO_ROOT,
        )
    except subprocess.TimeoutExpired:
        return False, f"timed out after {TIMEOUT_SECONDS}s", ""
    finally:
        Path(temp_path).unlink(missing_ok=True)

    output = (completed.stdout or "") + (completed.stderr or "")
    if PASS_MARKER in output:
        return True, "", output
    reason = "generation failed"
    for line in output.splitlines():
        if FAIL_MARKER in line:
            reason = line.strip()
            break
    return False, reason, output


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Create mobs from a MobCreator spec group.")
    parser.add_argument("--group", required=True, help="Spec group name under tools/rafa_mobs/mob_specs/")
    parser.add_argument("--mob", action="append", default=[], help="Only create this mob (repeatable)")
    parser.add_argument("--dry-run", action="store_true", help="Print the plan without invoking Godot")
    parser.add_argument("--force", action="store_true", help="Regenerate a mob whose folder already exists")
    args = parser.parse_args(argv)

    mobs, error = _load_group(args.group)
    if error:
        return _fail(args.group, error)

    mobs, error = _select_mobs(mobs, args.mob)
    if error:
        return _fail(args.group, error)

    for mob in mobs:
        name = str(mob.get("name", "")).strip()
        if not name:
            return _fail(args.group, "an entry is missing 'name'")
        if (REPO_ROOT / "mobs" / name).exists() and not args.force:
            return _fail(name, f"res://mobs/{name}/ already exists; pass --force to regenerate")

    if args.dry_run:
        for mob in mobs:
            print(f"DRY_RUN {mob['name']}: {mob.get('sprite_path', '')}")
        print(f"RAFA_MOBS_CREATE: DRY_RUN ({len(mobs)} mobs)")
        return 0

    godot = _godot_binary()
    if godot is None:
        print(
            "RAFA_MOBS_CREATE: FAIL godot: missing Godot binary (set GODOT_BIN or install godot)",
            file=sys.stderr,
        )
        return 2

    for mob in mobs:
        name = str(mob["name"])
        ok, reason, output = _create_one(godot, mob)
        if not ok:
            if output:
                print(output.rstrip(), file=sys.stderr)
            return _fail(name, reason)
        print(f"RAFA_MOBS_CREATE: created {name}")

    print(f"RAFA_MOBS_CREATE: PASS ({len(mobs)} mobs)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
