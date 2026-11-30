#!/usr/bin/env python3
"""Rafa mob SpriteFrames writer (design_docs/rafa-mobs-and-idle-migration.md).
Chunk 1: `--list` validates the sheets; `--build` writes one `.tres` per mob.
Chunk 2: `--verify` checks a written `.tres` without Godot.
Reuses build_ase.py's manifest loading, sheet validation, and output helpers."""

import argparse
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import build_ase as ase

def build_fail(mob, tag, reason):
    print(f"RAFA_FRAMES_BUILD: FAIL {mob} {tag}: {reason}"); sys.exit(1)

def list_fail(mob, sheet, reason):
    print(f"RAFA_FRAMES_LIST: FAIL {mob} {sheet}: {reason}"); sys.exit(1)

def verify_fail(mob, tag, reason):
    print(f"RAFA_FRAMES_VERIFY: FAIL {mob} {tag}: {reason}"); sys.exit(1)


def parse_args():
    p = argparse.ArgumentParser(description="Write SpriteFrames .tres files from Rafa mob manifests.")
    p.add_argument("--pack", required=True, help="manifest is tools/rafa_mobs/packs/<pack>.json")
    p.add_argument("--list", action="store_true", help="validate the manifest and its sheets")
    p.add_argument("--build", action="store_true", help="write _frames.tres files")
    p.add_argument("--verify", action="store_true", help="verify written _frames.tres files")
    p.add_argument("--mob", action="append", default=[], metavar="NAME", help="select a mob by manifest name (repeatable)")
    p.add_argument("--force", action="store_true", help="back up an existing .tres before writing")
    p.add_argument("--out-root", help="override the manifest output_root")
    return p.parse_args()

def frames_path(args, data, mob):
    out = ase.out_path(args, data, mob)
    return out.with_name(out.name[:-len(".ase")] + "_frames.tres")

def frame_duration(data):
    return data.get("frame_duration_ms", 100)

def loop_tag(tag):
    return tag.startswith(("idle", "run"))

def render_tres(data, mob, fw, fh, speed):
    lines = ['[gd_resource type="SpriteFrames" format=3]']
    for i, anim in enumerate(mob["animations"]):
        lines += ["", f'[ext_resource type="Texture2D" path="res://{data["source_root"]}/{anim["sheet"]}" id="tex_{i}"]']
    for i, anim in enumerate(mob["animations"]):
        for f in range(anim["expect_frames"]):
            lines += ["", f'[sub_resource type="AtlasTexture" id="atlas_{anim["tag"]}_{f}"]',
                      f'atlas = ExtResource("tex_{i}")',
                      f"region = Rect2({f * fw}, 0, {fw}, {fh})"]
    blocks = []
    for anim in mob["animations"]:
        frames = ", ".join(f'{{\n"duration": 1.0,\n"texture": SubResource("atlas_{anim["tag"]}_{f}")\n}}'
                           for f in range(anim["expect_frames"]))
        loop = "true" if loop_tag(anim["tag"]) else "false"
        blocks.append(f'{{\n"frames": [{frames}],\n"loop": {loop},\n"name": &"{anim["tag"]}",\n"speed": {speed}\n}}')
    lines += ["", "[resource]", f"animations = [{', '.join(blocks)}]", ""]
    return "\n".join(lines)

ATLAS_RE = re.compile(
    r'\[sub_resource type="AtlasTexture" id="([^"]+)"\]\s*\n'
    r'atlas = ExtResource\("([^"]+)"\)\s*\n'
    r'region = Rect2\(([^)]*)\)')
ANIM_RE = re.compile(
    r'"frames": \[(.*?)\],\s*(?:"loop": (true|false),\s*)?"name": &"([^"]+)",\s*"speed": ([0-9.eE+-]+)',
    re.S)
TEXTURE_RE = re.compile(r'"texture": SubResource\("([^"]+)"\)')

def parse_tres(text):
    regions = {}
    for atlas_id, _, region in ATLAS_RE.findall(text):
        try:
            regions[atlas_id] = tuple(float(v) for v in region.split(","))
        except ValueError:
            regions[atlas_id] = None
    anims = []
    for frames, loop, name, speed in ANIM_RE.findall(text):
        anims.append({"name": name, "frames": TEXTURE_RE.findall(frames),
                      "loop": loop == "true", "speed": float(speed)})
    return regions, anims

def check_region(regions, atlas_id, want, mob, tag, which):
    if atlas_id not in regions:
        verify_fail(mob, tag, f"missing {which} AtlasTexture {atlas_id}")
    if regions[atlas_id] is None:
        verify_fail(mob, tag, f"unparsable region on {atlas_id}")
    if regions[atlas_id] != want:
        verify_fail(mob, tag, f"{which} region {regions[atlas_id]} != {want}")

def run_verify(args, data):
    speed = 1000.0 / frame_duration(data)
    total_mobs = total_tags = total_frames = 0
    for mob in data["mobs"]:
        name = mob["name"]
        fw, fh = mob["frame"]["w"], mob["frame"]["h"]
        path = frames_path(args, data, mob)
        if not path.is_file():
            verify_fail(name, path.name, f"output not found: {path}")
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            verify_fail(name, path.name, f"cannot read: {exc}")
        regions, anims = parse_tres(text)
        expected = mob["animations"]
        if len(anims) != len(expected):
            verify_fail(name, path.name, f"animation count {len(anims)} != {len(expected)}")
        for anim, got in zip(expected, anims):
            tag, n = anim["tag"], anim["expect_frames"]
            if got["name"] != tag:
                verify_fail(name, tag, f"animation name {got['name']!r} != {tag!r}")
            if len(got["frames"]) != n:
                verify_fail(name, tag, f"frame count {len(got['frames'])} != {n}")
            want_loop = loop_tag(tag)
            if got["loop"] != want_loop:
                verify_fail(name, tag, f"loop {got['loop']} != {want_loop}")
            if abs(got["speed"] - speed) > 1e-6:
                verify_fail(name, tag, f"speed {got['speed']} != {speed}")
            if not got["frames"]:
                verify_fail(name, tag, "no frames")
            check_region(regions, got["frames"][0], (0.0, 0.0, float(fw), float(fh)),
                         name, tag, "first")
            check_region(regions, got["frames"][-1],
                         (float((n - 1) * fw), 0.0, float(fw), float(fh)), name, tag, "last")
        total_mobs += 1; total_tags += len(expected)
        total_frames += sum(a["expect_frames"] for a in expected)
        print(f"{name} -> {path}, {len(expected)} tags, {total_frames} frames")
    print(f"RAFA_FRAMES_VERIFY: PASS ({total_mobs} mobs, {total_tags} tags, {total_frames} frames)")

def main():
    args = parse_args()
    if args.build + args.list + args.verify != 1:
        ase.die("select one mode: --list, --build, or --verify")
    if (args.list or args.build) and not shutil.which("magick"):
        ase.die("missing required binary: magick")
    # Sheet validation lives in build_ase.py; its failures are reported under
    # this tool's marker.
    ase.list_fail = list_fail
    data = ase.load_manifest(args.pack)
    if data.get("pack") != args.pack:
        ase.die(f"manifest pack {data.get('pack')!r} != --pack {args.pack!r}")
    ase.check_manifest(data)
    mobs = data.get("mobs", [])
    if args.mob:
        unknown = [n for n in args.mob if n not in {m["name"] for m in mobs}]
        if unknown:
            ase.die(f"unknown --mob: {', '.join(unknown)}")
        data = dict(data, mobs=[m for m in mobs if m["name"] in set(args.mob)])
    if args.verify:
        run_verify(args, data)
        return
    speed = f"{1000.0 / frame_duration(data)}"
    total_anims = total_frames = total_files = 0
    for mob in data["mobs"]:
        name, fw, fh = mob["name"], mob["frame"]["w"], mob["frame"]["h"]
        _, frames = ase.collect_animations(data, mob)
        total_anims += len(mob["animations"]); total_frames += frames
        if args.list:
            print(f"{name} -> {frames_path(args, data, mob)}, {len(mob['animations'])} animations, {frames} frames")
            continue
        output = frames_path(args, data, mob)
        existed = output.is_file()
        if existed and not args.force:
            build_fail(name, output.name, "output already exists (use --force)")
        output.parent.mkdir(parents=True, exist_ok=True)
        if existed:
            backup = output.with_name(output.name + ".bak")
            backup.unlink(missing_ok=True)
            output.rename(backup)
        try:
            output.write_text(render_tres(data, mob, fw, fh, speed), encoding="utf-8")
        except OSError as exc:
            build_fail(name, output.name, f"write failed: {exc}")
        total_files += 1
        print(f"{name} -> {output}")
    if args.list:
        print(f"RAFA_FRAMES_LIST: PASS ({len(data['mobs'])} mobs, {total_anims} animations, {total_frames} frames)")
    else:
        print(f"RAFA_FRAMES_BUILD: PASS ({total_files} files, {total_anims} animations, {total_frames} frames)")

main()
