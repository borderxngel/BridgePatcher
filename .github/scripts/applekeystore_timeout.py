#!/usr/bin/env python3
"""
applekeystore_timeout.py: Detect AppleKeyStore "sks timeout" reports on the latest BridgePatcher

On T2 Macs, macOS Tahoe can wait for AppleKeyStore 20 times ("sks timeout strike
1..19"), then panic or shut down ("AppleSEPManager panic for "AppleKeyStore": sks
request timeout"). On the latest BridgePatcher this is usually one of two things:
  - NVRAM keys BridgePatcher can't rewrite at boot (left by older builds, or in
    GUIDs OpenCore can't write on T2), which only a native NVRAM reset removes
  - the T2 SEP hanging after an unclean shutdown (#1037), which a clean shutdown
    from a natively booted macOS clears

Used by .github/workflows/applekeystore-timeout-notice.yml. Reads the text of an
issue, discussion or comment and decides whether the reporter should be told what
to do. A notice is due when the text:
  - names the AppleKeyStore / sks timeout, and
  - names the latest BridgePatcher release (or a newer build), and
  - names no Mac model, or at least one T2 Mac (model_array.T2Macs).
Reports on older builds are left to the other notices, which ask to update first.

The text is untrusted data: it's only matched with regular expressions, never
run or passed to a shell.

Usage:
  applekeystore_timeout.py --root <repo> --text-file <file> --latest-tag <tag>
                           [--latest-name <release name>] [--json <out>]
  Exit code 0 either way; the decision is in the JSON ("notify": true/false).
"""

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from safari_cryptex_panic import (
    BUILD_PATTERN,
    find_models,
    load_t2_models,
)

TIMEOUT_PATTERNS = (
    re.compile(r"\bsks\s+(?:request\s+)?timeout\b", re.IGNORECASE),
    re.compile(r"\bsks\s+timeout\s+strike\b", re.IGNORECASE),
    re.compile(r"\bAppleSEPManager\s+panic\s+for\s+\W?AppleKeyStore\b", re.IGNORECASE),
    re.compile(r"\bAppleKeyStore\b[^\n]{0,40}\btime(?:d)?\s?out\b", re.IGNORECASE),
)
# "4.0.0 beta 6" in a release name such as "4.0.0.2006000 - 4.0.0 beta 6"
RELEASE_NAME_PATTERN = re.compile(r"\b4\.0\.0[\s_-]+(beta|RC)[\s._-]*(\d+)\b", re.IGNORECASE)


def written_pattern(latest_name: str):
    """
    Pattern for the written form of the latest release ("beta 6", "4.0.0-beta6"),
    or None if the release name has none
    """
    match = RELEASE_NAME_PATTERN.search(latest_name or "")
    if not match:
        return None
    kind, number = match.group(1), match.group(2)
    return re.compile(
        r"\b(?:bridge\s*patcher|4\.0\.0)?[\s_-]*v?[\s_-]*" + re.escape(kind) + r"[\s._-]*" + number + r"(?!\d|\.\d)",
        re.IGNORECASE,
    )


def find_latest_versions(text: str, latest_tag: str, latest_name: str) -> list:
    """
    BridgePatcher builds named in the text that are the latest release or newer
    """
    latest = BUILD_PATTERN.search(latest_tag or "")
    if not latest:
        raise ValueError(f"Latest release tag isn't a 4.0.0 beta build: {latest_tag!r}")
    latest_build = int(latest.group(1))

    found = []
    for match in BUILD_PATTERN.finditer(text):
        if int(match.group(1)) >= latest_build:
            found.append(match.group(0))
    pattern = written_pattern(latest_name)
    if pattern:
        for match in pattern.finditer(text):
            found.append(match.group(0).strip())
    return list(dict.fromkeys(found))


def check(text: str, t2_models: set, latest_tag: str, latest_name: str) -> dict:
    timeout = any(pattern.search(text) for pattern in TIMEOUT_PATTERNS)
    versions = find_latest_versions(text, latest_tag, latest_name)
    models = find_models(text)
    t2_named = [model for model in models if model in t2_models]
    # AppleKeyStore talks to the T2's SEP; a report naming only non-T2 Macs is
    # something else. No model at all still counts.
    only_non_t2 = bool(models) and not t2_named

    reasons = []
    if timeout:
        reasons.append("mentions the AppleKeyStore / sks timeout")
    if versions:
        reasons.append("latest BridgePatcher: " + ", ".join(versions))
    if t2_named:
        reasons.append("T2 Mac: " + ", ".join(t2_named))
    if only_non_t2:
        reasons.append("only non-T2 Macs named: " + ", ".join(models))

    return {
        "notify": timeout and bool(versions) and not only_non_t2,
        "timeout": timeout,
        "versions": versions,
        "models": models,
        "t2_models": t2_named,
        "reasons": reasons,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--root", type=Path, required=True, help="BridgePatcher checkout (for model_array.py)")
    parser.add_argument("--text-file", type=Path, required=True, help="Issue, discussion or comment text to check")
    parser.add_argument("--latest-tag", required=True, help="Tag of the latest release, e.g. 4.0.0.2006000")
    parser.add_argument("--latest-name", default="", help="Name of the latest release, e.g. '4.0.0.2006000 - 4.0.0 beta 6'")
    parser.add_argument("--json", type=Path, help="Write the result here (default: stdout)")
    args = parser.parse_args()

    text = args.text_file.read_text(encoding="utf-8", errors="replace")
    result = check(text, load_t2_models(args.root), args.latest_tag, args.latest_name)
    output = json.dumps(result, indent=2)
    if args.json:
        args.json.write_text(output + "\n", encoding="utf-8")
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
