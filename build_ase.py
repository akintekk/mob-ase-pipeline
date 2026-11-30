#!/usr/bin/env python3
"""Rafa mob .ase pipeline (design_docs/rafa-mob-ase-pipeline.md).
Chunk 3: manifest loading and `--list` preflight validation.
Chunk 4: `--build` writes the spec and invokes ase_builder.lua.
Chunk 5: `--verify` checks layers, tags, ranges, durations, and pixels."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PACKS_DIR = REPO_ROOT / "tools" / "rafa_mobs" / "packs"

def die(msg, code=2):
    print(f"error: {msg}", file=sys.stderr); sys.exit(code)

def list_fail(mob, sheet, reason):
    print(f"RAFA_ASE_LIST: FAIL {mob} {sheet}: {reason}"); sys.exit(1)

def build_fail(mob, sheet, reason):
    print(f"RAFA_ASE_BUILD: FAIL {mob} {sheet}: {reason}"); sys.exit(1)

def req(mob, sheet, cond, reason):
    if not cond:
        list_fail(mob, sheet, reason)

def parse_args():
    p = argparse.ArgumentParser(description="Build .ase sources from Rafa mob spritesheets.")
    p.add_argument("--pack", required=True, help="manifest is tools/rafa_mobs/packs/<pack>.json")
    p.add_argument("--list", action="store_true", help="validate the manifest and its sheets")
    p.add_argument("--build", action="store_true", help="assemble .ase files (Chunk 4)")
    p.add_argument("--verify", action="store_true", help="verify built .ase files against the manifest")
    p.add_argument("--mob", action="append", default=[], metavar="NAME", help="select a mob by manifest name (repeatable)")
    p.add_argument("--force", action="store_true", help="overwrite existing outputs (build)")
    p.add_argument("--out-root", help="override the manifest output_root (build/verify)")
    return p.parse_args()

def load_manifest(pack):
    path = PACKS_DIR / f"{pack}.json"
    if not path.is_file():
        die(f"manifest not found: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        list_fail("-", "-", f"cannot read manifest {path.name}: {exc}")

def check_manifest(data):
    names, outputs = set(), set()
    for mob in data.get("mobs", []):
        name, output = mob.get("name", ""), mob.get("output", "")
        fw, fh = mob.get("frame", {}).get("w", 0), mob.get("frame", {}).get("h", 0)
        anims = mob.get("animations", [])
        req("-", "-", bool(name) and name not in names, f"empty or duplicate mob name {name!r}")
        req(name, "-", bool(output) and output not in outputs, f"empty or duplicate output path {output!r}")
        req(name, "-", isinstance(fw, int) and isinstance(fh, int) and fw > 0 and fh > 0, f"invalid frame size {fw}x{fh}")
        req(name, "-", bool(anims), "no animations")
        names.add(name); outputs.add(output)
        tags = set()
        for anim in anims:
            tag, sheet = anim.get("tag", ""), anim.get("sheet", "")
            expect = anim.get("expect_frames", 0)
            req(name, sheet, bool(tag) and tag not in tags, f"empty or duplicate tag {tag!r}")
            req(name, "-", bool(sheet) and "all animations" not in sheet, "empty sheet path or all animations sheet")
            req(name, sheet, isinstance(expect, int) and expect > 0, f"invalid expect_frames {expect!r}")
            tags.add(tag)

def sheet_dims(path):
    proc = subprocess.run(["magick", "identify", "-format", "%w %h", str(path)], capture_output=True, text=True)
    try:
        return (int(proc.stdout.split()[0]), int(proc.stdout.split()[1])) if proc.returncode == 0 else None
    except (IndexError, ValueError):
        return None

def read_alpha(path, mob, sheet):
    proc = subprocess.run(["magick", str(path), "-alpha", "extract", "-depth", "8", "gray:-"], capture_output=True)
    req(mob, sheet, proc.returncode == 0, "magick alpha extract failed: " + proc.stderr.decode(errors="replace").strip())
    return proc.stdout

def cell_empty(buf, w, fw, fh, c):
    x0, x1 = c * fw, (c + 1) * fw
    return not any(any(buf[r * w + x0:r * w + x1]) for r in range(fh))

def count_frames(buf, w, fw, fh, mob, sheet):
    empty = [cell_empty(buf, w, fw, fh, c) for c in range(w // fw)]
    filled = [i for i, e in enumerate(empty) if not e]
    req(mob, sheet, bool(filled) and filled[0] == 0, "leading fully transparent cell 0")
    interior = next((i for i in range(filled[0], filled[-1] + 1) if empty[i]), None)
    req(mob, sheet, interior is None, f"interior fully transparent cell {interior}")
    return filled[-1] + 1

def validate_sheet(path, rel, fw, fh, expect, mob):
    req(mob, rel, path.is_file(), f"sheet not found: {path}")
    dims = sheet_dims(path)
    req(mob, rel, dims is not None, "magick identify failed")
    w, h = dims
    req(mob, rel, h == fh, f"sheet height {h} != frame height {fh}")
    req(mob, rel, w % fw == 0, f"sheet width {w} not divisible by frame width {fw} (remainder {w % fw})")
    buf = read_alpha(path, mob, rel)
    req(mob, rel, len(buf) == w * h, f"alpha buffer {len(buf)} bytes != {w}x{h}={w * h}")
    frames = count_frames(buf, w, fw, fh, mob, rel)
    req(mob, rel, frames == expect, f"frames after trailing-empty trim: {frames} != expect_frames {expect}")
    return frames

def run_list(data):
    source_root = REPO_ROOT / data.get("source_root", "")
    total_anims = total_frames = 0
    for mob in data["mobs"]:
        fw, fh = mob["frame"]["w"], mob["frame"]["h"]
        frames = sum(validate_sheet(source_root / a["sheet"], a["sheet"], fw, fh, a["expect_frames"], mob["name"])
                     for a in mob["animations"])
        total_anims += len(mob["animations"]); total_frames += frames
        print(f"{mob['name']} -> {mob['output']}, {len(mob['animations'])} animations, {frames} frames")
    print(f"RAFA_ASE_LIST: PASS ({len(data['mobs'])} mobs, {total_anims} animations, {total_frames} frames)")

def require_bins(*bins):
    missing = [b for b in bins if not shutil.which(b)]
    if missing:
        die(f"missing required binaries: {', '.join(missing)}")

def resolve_aseprite():
    bin_path = os.environ.get("ASEPRITE_BIN") or shutil.which("aseprite")
    if not bin_path:
        die("aseprite not found: set ASEPRITE_BIN or install the 'aseprite' shim")
    proc = subprocess.run([bin_path, "-b", "--version"], capture_output=True, text=True)
    if proc.returncode != 0:
        die(f"aseprite -b --version failed for {bin_path}: {(proc.stderr or proc.stdout).strip()}")
    return bin_path

def out_path(args, data, mob):
    root = Path(args.out_root) if args.out_root else Path(data.get("output_root", ""))
    if not root.is_absolute():
        root = REPO_ROOT / root
    return root / mob["output"]

def collect_animations(data, mob):
    fw, fh = mob["frame"]["w"], mob["frame"]["h"]
    anims, frames = [], 0
    for a in mob["animations"]:
        path = (REPO_ROOT / data["source_root"] / a["sheet"]).resolve()
        n = validate_sheet(path, a["sheet"], fw, fh, a["expect_frames"], mob["name"])
        anims.append({"tag": a["tag"], "sheet": str(path), "frames": n})
        frames += n
    return anims, frames

def run_build(args, data):
    ase = resolve_aseprite()
    lua = REPO_ROOT / "tools" / "rafa_mobs" / "ase_builder.lua"
    total_files = total_frames = 0
    for mob in data["mobs"]:
        anims, frames = collect_animations(data, mob)
        fw, fh = mob["frame"]["w"], mob["frame"]["h"]
        output = out_path(args, data, mob)
        existed = output.is_file()
        if existed and not args.force:
            build_fail(mob["name"], str(output), "output already exists (use --force)")
        output.parent.mkdir(parents=True, exist_ok=True)
        if existed:
            backup = output.with_name(output.name + ".bak")
            backup.unlink(missing_ok=True)
            output.rename(backup)
        created = not existed
        spec = {"frame_w": fw, "frame_h": fh,
                "frame_duration_ms": data.get("frame_duration_ms", 100),
                "layer_name": "Sprite Sheet", "animations": anims}
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tf:
            json.dump(spec, tf)
            spec_path = tf.name
        try:
            proc = subprocess.run(
                [ase, "-b",
                 "--script-param", f"spec={spec_path}",
                 "--script-param", f"out={output}",
                 "--script", str(lua)],
                capture_output=True, text=True)
        finally:
            Path(spec_path).unlink(missing_ok=True)
        if proc.returncode != 0:
            if created and output.is_file():
                output.unlink()
            build_fail(mob["name"], output.name,
                       f"aseprite exited {proc.returncode}: {(proc.stderr or proc.stdout).strip()}")
        if not output.is_file():
            build_fail(mob["name"], output.name, "aseprite exited 0 but wrote no output")
        total_files += 1; total_frames += frames
        print(f"{mob['name']} -> {output}")
    print(f"RAFA_ASE_BUILD: PASS ({total_files} files, {total_frames} frames)")

def verify_fail(mob, tag, reason):
    print(f"RAFA_ASE_VERIFY: FAIL {mob} {tag}: {reason}"); sys.exit(1)

def run_ase(ase, argv, mob, tag, what):
    proc = subprocess.run([ase, "-b", *argv], capture_output=True, text=True)
    if proc.returncode != 0:
        verify_fail(mob, tag, f"aseprite {what} failed: {(proc.stderr or proc.stdout).strip()}")
    return proc

def run_verify(args, data):
    ase = resolve_aseprite()
    source_root = REPO_ROOT / data["source_root"]
    dur = data.get("frame_duration_ms", 100)
    total_mobs = total_tags = total_frames = 0
    for mob in data["mobs"]:
        name = mob["name"]
        fw, fh = mob["frame"]["w"], mob["frame"]["h"]
        anims = mob["animations"]
        output = out_path(args, data, mob)
        if not output.is_file():
            verify_fail(name, output.name, f"output not found: {output}")
        layers = [l.strip() for l in run_ase(ase, ["--list-layers", str(output)],
                                             name, output.name, "--list-layers").stdout.splitlines() if l.strip()]
        if layers != ["Sprite Sheet"]:
            verify_fail(name, output.name, f"layers {layers} != ['Sprite Sheet']")
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            jpath = tmp / "tags.json"
            run_ase(ase, [str(output), "--list-tags", "--data", str(jpath), "--format", "json-array"],
                    name, output.name, "--list-tags --data")
            info = json.loads(jpath.read_text(encoding="utf-8"))
            frames = info.get("frames", [])
            expected_total = sum(a["expect_frames"] for a in anims)
            if len(frames) != expected_total:
                verify_fail(name, output.name, f"frame count {len(frames)} != expected {expected_total}")
            for i, frame in enumerate(frames):
                if frame.get("duration") != dur:
                    verify_fail(name, output.name, f"frame {i} duration {frame.get('duration')} != {dur}")
            ftags = info.get("meta", {}).get("frameTags", [])
            if len(ftags) != len(anims):
                verify_fail(name, output.name, f"tag count {len(ftags)} != expected {len(anims)}")
            cursor = 0
            for anim, ft in zip(anims, ftags):
                expect = anim["expect_frames"]
                want = {"name": anim["tag"], "from": cursor, "to": cursor + expect - 1}
                cursor += expect
                got = {k: ft.get(k) for k in want}
                if got != want:
                    verify_fail(name, anim["tag"], f"tag {got} != expected {want}")
            for anim in anims:
                tag, expect = anim["tag"], anim["expect_frames"]
                png = tmp / f"{tag}.png"
                run_ase(ase, ["--tag", tag, str(output), "--sheet", str(png)],
                        name, tag, f"--tag {tag} export")
                crop_w = expect * fw
                sheet = source_root / anim["sheet"]
                exported = subprocess.run(["magick", str(png), "-depth", "8", "rgba:-"], capture_output=True)
                source = subprocess.run(
                    ["magick", str(sheet), "-crop", f"{crop_w}x{fh}+0+0", "+repage", "-depth", "8", "rgba:-"],
                    capture_output=True)
                for label, proc in (("exported png", exported), ("source crop", source)):
                    if proc.returncode != 0:
                        verify_fail(name, tag, f"magick failed on {label}: "
                                    + proc.stderr.decode(errors="replace").strip())
                got_px, want_px = exported.stdout, source.stdout
                if len(got_px) != len(want_px):
                    verify_fail(name, tag, f"exported pixel data {len(got_px)} bytes != "
                                f"source crop {len(want_px)} bytes ({crop_w}x{fh})")
                diff = next((i for i in range(len(got_px)) if got_px[i] != want_px[i]), None)
                if diff is not None:
                    frame_index = (diff // 4 % crop_w) // fw
                    verify_fail(name, tag, f"pixel mismatch at frame index {frame_index} (byte {diff})")
        total_mobs += 1; total_tags += len(anims); total_frames += expected_total
        print(f"{name} -> {output}, {len(anims)} tags, {expected_total} frames")
    print(f"RAFA_ASE_VERIFY: PASS ({total_mobs} mobs, {total_tags} tags, {total_frames} frames)")

def main():
    args = parse_args()
    if args.build and args.list:
        die("select one mode: --list or --build")
    if (args.build or args.list) and args.verify:
        die("select one mode: --list, --build, or --verify")
    if not (args.list or args.build or args.verify):
        die("no mode selected; use --list, --build, or --verify")
    if args.list:
        require_bins("magick", "aseprite")
    else:
        require_bins("magick")
    data = load_manifest(args.pack)
    req("-", "-", data.get("pack") == args.pack, f"manifest pack {data.get('pack')!r} != --pack {args.pack!r}")
    check_manifest(data)
    mobs = data.get("mobs", [])
    if args.mob:
        unknown = [n for n in args.mob if n not in {m["name"] for m in mobs}]
        if unknown:
            die(f"unknown --mob: {', '.join(unknown)}")
        data = dict(data, mobs=[m for m in mobs if m["name"] in set(args.mob)])
    if args.list:
        run_list(data)
    elif args.build:
        run_build(args, data)
    else:
        run_verify(args, data)

if __name__ == "__main__":
    main()
