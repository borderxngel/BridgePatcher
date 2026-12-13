#!/usr/bin/env python3
"""check_t1_aks_patch.py: verify the T1 AppleKeyStore-Tahoe Class C Kernel -> Patch entry.

Checks that the OpenCore Kernel -> Patch entry in payloads/Config/config.plist:
  1. Has valid template metadata (Enabled=False, Identifier=com.apple.driver.AppleKeyStore,
     MinKernel=25.0.0, Count=1, equal-length Find/Replace/Mask/ReplaceMask).
  2. Matches the x86_64 slice of the bundled AppleKeyStore-Tahoe.kext executable
     (resolved from constants.py t1_key_store_tahoe_version) exactly once using
     OpenCore's DataPatcher masked byte comparison.
  3. Matches stock macOS AppleKeyStore.kext zero times when checked on macOS or
     when --stock-aks is provided.
"""

from __future__ import annotations

import argparse
import ast
import plistlib
import struct
import sys
import zipfile
from pathlib import Path

PATCH_COMMENT = "Fix AppleKeyStore-Tahoe 1.2.0 Class C handle/selector checks"
DEFAULT_STOCK_AKS = Path("/System/Library/Extensions/AppleKeyStore.kext/Contents/MacOS/AppleKeyStore")


def _extract_x86_64_slice(raw: bytes) -> bytes:
    if len(raw) >= 8 and struct.unpack(">I", raw[:4])[0] == 0xCAFEBABE:
        nfat = struct.unpack(">I", raw[4:8])[0]
        for i in range(nfat):
            cputype, _, off, size, _ = struct.unpack(">IIIII", raw[8 + i * 20 : 28 + i * 20])
            if cputype == 0x01000007:
                return raw[off : off + size]
        raise RuntimeError("No x86_64 slice in fat Mach-O")
    return raw


def _read_aks_version(root: Path) -> str:
    const_path = root / "bridgepatcher" / "constants.py"
    tree = ast.parse(const_path.read_text(encoding="utf-8"), filename=str(const_path))
    for node in ast.walk(tree):
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Attribute) and node.target.attr == "t1_key_store_tahoe_version":
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                return node.value.value
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Attribute) and target.attr == "t1_key_store_tahoe_version":
                    if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                        return node.value.value
    raise RuntimeError("Could not find t1_key_store_tahoe_version in bridgepatcher/constants.py")


def find_masked_matches(blob: bytes, pattern: bytes, mask: bytes) -> list[int]:
    """Return all byte offsets in blob matching OpenCore's DataPatcher masked find."""
    pat_len = len(pattern)
    if pat_len == 0 or len(mask) != pat_len or pat_len > len(blob):
        return []

    masked_pat = bytes(p & m for p, m in zip(pattern, mask))
    # Find longest contiguous run of exact (0xFF) mask bytes to anchor fast scans
    best_start, best_len = -1, 0
    cur_start, cur_len = -1, 0
    for idx, m in enumerate(mask):
        if m == 0xFF:
            if cur_start < 0:
                cur_start = idx
            cur_len += 1
            if cur_len > best_len:
                best_start, best_len = cur_start, cur_len
        else:
            cur_start, cur_len = -1, 0

    check_positions = [(i, masked_pat[i], mask[i]) for i in range(pat_len) if mask[i] != 0]
    matches: list[int] = []

    if best_len >= 4:
        anchor = masked_pat[best_start : best_start + best_len]
        pos = 0
        limit = len(blob) - pat_len
        while True:
            hit = blob.find(anchor, pos)
            if hit < 0:
                break
            start = hit - best_start
            if 0 <= start <= limit:
                if all((blob[start + i] & m) == mp for i, mp, m in check_positions):
                    matches.append(start)
            pos = hit + 1
    else:
        for start in range(len(blob) - pat_len + 1):
            if all((blob[start + i] & m) == mp for i, mp, m in check_positions):
                matches.append(start)
    return matches


def verify_root(root: Path, stock_aks: Path | None = None) -> list[str]:
    errors: list[str] = []
    version = _read_aks_version(root)
    if version != "1.2.0":
        print(f"Skipping Class C 1.2.0 patch binary check: bundled AppleKeyStore-Tahoe is {version}")
        return []

    cfg_path = root / "payloads" / "Config" / "config.plist"
    cfg = plistlib.loads(cfg_path.read_bytes())
    patches = [
        p for p in cfg.get("Kernel", {}).get("Patch", [])
        if isinstance(p, dict) and p.get("Comment") == PATCH_COMMENT
    ]
    if len(patches) != 1:
        return [f"Expected exactly 1 '{PATCH_COMMENT}' Kernel -> Patch entry, found {len(patches)}"]

    patch = patches[0]
    if patch.get("Enabled") is not False:
        errors.append("Template config.plist entry must keep Enabled=False (enabled only when T1 Touch ID is opt-in)")
    if patch.get("Identifier") != "com.apple.driver.AppleKeyStore":
        errors.append(f"Unexpected Identifier: {patch.get('Identifier')!r}")
    if patch.get("MinKernel") != "25.0.0":
        errors.append(f"Unexpected MinKernel: {patch.get('MinKernel')!r} (expected '25.0.0')")
    if patch.get("Count") != 1:
        errors.append(f"Unexpected Count: {patch.get('Count')!r} (expected 1)")

    find_bytes = patch.get("Find", b"")
    mask_bytes = patch.get("Mask", b"")
    repl_bytes = patch.get("Replace", b"")
    rmask_bytes = patch.get("ReplaceMask", b"")
    lengths = {len(find_bytes), len(mask_bytes), len(repl_bytes), len(rmask_bytes)}
    if not find_bytes or len(lengths) != 1:
        return errors + [
            f"Find/Mask/Replace/ReplaceMask lengths must be non-empty and equal "
            f"({len(find_bytes)}, {len(mask_bytes)}, {len(repl_bytes)}, {len(rmask_bytes)})"
        ]

    zip_path = root / "payloads" / "Kexts" / "Misc" / f"AppleKeyStore-Tahoe-v{version}.zip"
    if not zip_path.is_file():
        return errors + [f"Missing bundled kext archive: {zip_path.relative_to(root)}"]

    with zipfile.ZipFile(zip_path, "r") as zf:
        exec_members = [
            n for n in zf.namelist()
            if n.endswith("/Contents/MacOS/AppleKeyStore") and not n.startswith("__MACOSX/")
        ]
        if len(exec_members) != 1:
            return errors + [f"Expected 1 AppleKeyStore Mach-O in {zip_path.name}, found {exec_members}"]
        bundled_bin = _extract_x86_64_slice(zf.read(exec_members[0]))

    bundled_hits = find_masked_matches(bundled_bin, find_bytes, mask_bytes)
    if len(bundled_hits) != 1:
        errors.append(
            f"Expected exactly 1 match in bundled {zip_path.name} ({exec_members[0]}), "
            f"got {len(bundled_hits)} ({[hex(h) for h in bundled_hits]})"
        )
    else:
        print(f"OK: bundled {zip_path.name} matched once at {hex(bundled_hits[0])} ({len(find_bytes)} bytes)")

    stock_path = stock_aks or (DEFAULT_STOCK_AKS if DEFAULT_STOCK_AKS.is_file() else None)
    if stock_path and stock_path.is_file():
        stock_bin = _extract_x86_64_slice(stock_path.read_bytes())
        stock_hits = find_masked_matches(stock_bin, find_bytes, mask_bytes)
        if stock_hits:
            errors.append(
                f"Patch unexpectedly matched stock {stock_path} at {[hex(h) for h in stock_hits]} (expected 0 matches)"
            )
        else:
            print(f"OK: stock {stock_path} matched 0 times")

    return errors


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=Path("."))
    ap.add_argument("--stock-aks", type=Path, help="Optional stock macOS AppleKeyStore Mach-O to verify 0 matches")
    args = ap.parse_args()

    try:
        errors = verify_root(args.root.resolve(), args.stock_aks.resolve() if args.stock_aks else None)
    except Exception as error:
        print(f"::error::check_t1_aks_patch failed: {error}", file=sys.stderr)
        return 2

    if errors:
        for err in errors:
            print(f"::error::{err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
