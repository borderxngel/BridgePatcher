#!/usr/bin/env python3
"""
check_shutdown_panics.py: catch T2 EFI builds after which a forced power-off can
end in a kernel panic on the next boot.

A forced power-off (holding the power button, or a panic that halts instead of
rebooting) leaves the T2's SEP keystore wedged. The next macOS boot then panics
with "AppleKeyStore: sks request timeout" (see applekeystore-timeout-notice.yml).
Two things in the EFI decide whether that happens:

  halt-on-panic     boot-args with a non-zero debug= that lacks DB_REBOOT_ALWAYS
                    (0x100000). With csr-active-config 0x0803 XNU then sets
                    _panicDebugging, skips AppleSMC kPEPanicEnd and halts after
                    any panic until the user forces a power-off - which wedges
                    the keystore, so the next boot panics too (a panic loop).
                    build.py and misc._debug_handling() are written to avoid
                    this; the check makes sure every option combination still
                    does.
  no-shutdown-fix   T2ShutdownFix.efi (github.com/cook0001/T2-Drivers) isn't in
                    UEFI > Drivers, enabled and after OpenRuntime.efi. It runs
                    boot.efi's pre-shutdown steps when Shut Down is chosen in
                    the picker, which is what clears the wedged keystore after
                    a forced power-off. Without it, OpenCore's Shut Down doesn't
                    clear it and the only way out is an NVRAM reset.

Like check_secure_boot_model.py, this runs the real EFI builder for every T2
model (off macOS with the same inert stubs) for these option sets:

  default           what a user gets without touching any setting
  debug-options     verbose boot, power button NMI and debug kexts all on

Usage:
  check_shutdown_panics.py --root DIR [--baseline DIR] --json OUT [--summary OUT.md]

Exit code: 0 = OK, 1 = problems (new ones, if --baseline is given),
           2 = the check itself could not run against --root.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

CASES = ["default", "debug-options"]

APPLE_NVRAM_UUID = "7C436110-AB2A-4BBB-A880-FE41995C9F82"
DB_REBOOT_ALWAYS = 0x100000
SHUTDOWN_FIX     = "T2ShutdownFix.efi"
OPEN_RUNTIME     = "OpenRuntime.efi"

WORKER_TIMEOUT = 30 * 60


# ----------------------------------------------------------------------------
# Worker side - runs inside a subprocess, with cwd/sys.path set to the tree
# ----------------------------------------------------------------------------

def _problem(case, subject, rule, message):
    return {"case": case, "subject": subject, "rule": rule, "message": message}


def _halting_debug_values(boot_args: str) -> list:
    halting = []
    for token in boot_args.split():
        if not token.startswith("debug="):
            continue
        value = token.split("=", 1)[1]
        try:
            flags = int(value, 0)
        except ValueError:
            halting.append(value)
            continue
        if flags and not flags & DB_REBOOT_ALWAYS:
            halting.append(value)
    return halting


def _check_config(case: str, model: str, config: dict, drivers_dir: Path) -> list:
    problems = []

    boot_args = config.get("NVRAM", {}).get("Add", {}).get(APPLE_NVRAM_UUID, {}).get("boot-args", "")
    for value in _halting_debug_values(boot_args):
        problems.append(_problem(case, model, "halt-on-panic",
            f"boot-args has debug={value} without DB_REBOOT_ALWAYS (0x100000): with SIP at 0x0803 every panic "
            "halts until a forced power-off, which wedges the T2 keystore so the next boot panics with "
            "'sks request timeout' as well"))

    if case != "default":
        return problems  # the driver list doesn't depend on the debug options

    drivers = [d for d in config.get("UEFI", {}).get("Drivers", []) if isinstance(d, dict)]
    paths = [d.get("Path") for d in drivers]
    fix = next((d for d in drivers if d.get("Path") == SHUTDOWN_FIX), None)
    if fix is None or fix.get("Enabled") is not True or not (drivers_dir / SHUTDOWN_FIX).is_file():
        why = ("isn't in UEFI > Drivers" if fix is None else
               "is in UEFI > Drivers but disabled" if fix.get("Enabled") is not True else
               "is enabled but missing from EFI/OC/Drivers")
        problems.append(_problem(case, model, "no-shutdown-fix",
            f"{SHUTDOWN_FIX} {why}: after a forced power-off, Shut Down in the picker can't clear the wedged "
            "keystore and the next boot panics with 'sks request timeout' until the user resets NVRAM"))
    elif OPEN_RUNTIME in paths and paths.index(SHUTDOWN_FIX) < paths.index(OPEN_RUNTIME):
        problems.append(_problem(case, model, "no-shutdown-fix",
            f"{SHUTDOWN_FIX} is loaded before {OPEN_RUNTIME}, so it can't unhook ResetSystem cleanly at "
            "ExitBootServices"))
    return problems


def _worker(root: str, case: str, out_path: str) -> None:
    import copy
    import logging
    import plistlib

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import check_secure_boot_model as sbm  # shared stubs and package alias

    os.chdir(root)
    sys.path.insert(0, root)
    sbm._use_package(root)
    if sys.platform != "darwin":
        sbm._install_stubs()
    logging.disable(logging.CRITICAL)

    from bridgepatcher import constants
    from bridgepatcher.datasets import example_data, model_array, os_data, smbios_data
    from bridgepatcher.efi_builder import build
    from bridgepatcher.support import utilities

    utilities.disable_cls()
    utilities.get_nvram = lambda *args, **kwargs: None
    utilities.get_rom = lambda *args, **kwargs: None

    problems, checked, errors = [], 0, []
    for model in [m for m in model_array.T2Macs if m in smbios_data.smbios_dictionary]:
        c = constants.Constants()
        c.computer = copy.deepcopy(example_data.iMac.iMac201_Stock)
        c.detected_os = os_data.os_data.tahoe
        c.validate = True
        c.custom_model = model
        if case == "debug-options":
            c.verbose_debug = True
            c.power_button_nmi = True
            c.kext_debug = True

        efi = Path(c.opencore_release_folder) / "EFI" / "OC"
        config_path = efi / "config.plist"
        if config_path.exists():
            config_path.unlink()
        try:
            build.BuildOpenCore(model, c)
            if not config_path.exists():
                raise RuntimeError("builder did not write EFI/OC/config.plist")
            with config_path.open("rb") as f:
                config = plistlib.load(f)
        except SystemExit as e:
            errors.append({"case": case, "subject": model, "message": f"builder exited with code {e.code}"})
            continue
        except Exception as e:  # noqa: BLE001 - any builder failure is reported as "couldn't check"
            errors.append({"case": case, "subject": model, "message": str(e)[:300]})
            continue
        checked += 1
        if case == "debug-options" and not any(t.startswith("debug=") for t in
                config.get("NVRAM", {}).get("Add", {}).get(APPLE_NVRAM_UUID, {}).get("boot-args", "").split()):
            errors.append({"case": case, "subject": model,
                           "message": "power button NMI is on but the build has no debug= boot-arg to check"})
        problems.extend(_check_config(case, model, config, efi / "Drivers"))

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"case": case, "checked": checked, "problems": problems, "errors": errors}, f)


# ----------------------------------------------------------------------------
# Driver side
# ----------------------------------------------------------------------------

def run_tree(root: Path) -> dict:
    results = {"cases": {}, "problems": [], "errors": [], "fatal": None}
    for case in CASES:
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tmp:
            out = tmp.name
        start = time.time()
        try:
            proc = subprocess.run(
                [sys.executable, os.path.abspath(__file__), "--worker", "--root", str(root), "--case", case, "--out", out],
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=WORKER_TIMEOUT, check=False,
            )
            data = json.loads(Path(out).read_text(encoding="utf-8")) if proc.returncode == 0 else None
        except subprocess.TimeoutExpired:
            proc, data = None, None
        finally:
            Path(out).unlink(missing_ok=True)

        if data is None:
            tail = (proc.stderr.decode("utf-8", "replace")[-1500:] if proc else "timed out")
            results["fatal"] = results["fatal"] or f"{case}: the check could not run ({tail.strip().splitlines()[-1] if tail.strip() else 'no output'})"
            results["cases"][case] = {"checked": 0, "problems": 0, "errors": 1, "seconds": round(time.time() - start)}
            print(f"[{case}] could not run:\n{tail}", file=sys.stderr)
            continue

        results["cases"][case] = {"checked": data["checked"], "problems": len(data["problems"]),
                                  "errors": len(data["errors"]), "seconds": round(time.time() - start)}
        results["problems"].extend(data["problems"])
        results["errors"].extend(data["errors"])
        print(f"[{case}] checked {data['checked']}, problems {len(data['problems'])}, "
              f"could not check {len(data['errors'])} ({round(time.time() - start)}s)")

    if not results["fatal"] and not any(c["checked"] for c in results["cases"].values()):
        results["fatal"] = "nothing could be checked - every build failed"
    return results


def _key(p):
    return (p["case"], p["subject"], p["rule"])


def write_summary(path: str, result: dict) -> None:
    lines = ["## Forced power-off panic check (T2)", ""]
    if result["fatal"]:
        lines.append(f"❌ The check could not run: `{result['fatal']}`")
    elif result["new"]:
        lines.append(f"❌ {len(result['new'])} problem(s)")
    else:
        lines.append("✅ No T2 build found after which a forced power-off can end in a kernel panic.")
    lines += ["", "| Case | Checked | Problems | Couldn't check |", "|---|---|---|---|"]
    for case, c in result["cases"].items():
        lines.append(f"| `{case}` | {c['checked']} | {c['problems']} | {c['errors']} |")
    for title, items in (("Problems", result["new"]), ("Already on main", result["known"])):
        if items:
            lines += ["", f"### {title}", "", "| Case | Model | Rule | Problem |", "|---|---|---|---|"]
            lines += [f"| `{p['case']}` | `{p['subject']}` | `{p['rule']}` | {p['message']} |" for p in items[:200]]
    lines += ["", "<sub>Runs the real EFI builder with simulated hardware; it can't show that a build boots on a real T2 Mac.</sub>"]
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--baseline")
    parser.add_argument("--json")
    parser.add_argument("--summary")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--case", help=argparse.SUPPRESS)
    parser.add_argument("--out", help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.worker:
        _worker(os.path.abspath(args.root), args.case, args.out)
        return 0

    print(f"== Checking {args.root}")
    current = run_tree(Path(args.root).resolve())

    known_keys = set()
    if args.baseline:
        print(f"== Checking baseline {args.baseline}")
        base = run_tree(Path(args.baseline).resolve())
        if base["fatal"]:
            print(f"baseline could not be checked ({base['fatal']}) - treating every problem as new")
        else:
            known_keys = {_key(p) for p in base["problems"]}

    new = [p for p in current["problems"] if _key(p) not in known_keys]
    known = [p for p in current["problems"] if _key(p) in known_keys]
    result = {"fatal": current["fatal"], "cases": current["cases"], "new": new, "known": known,
              "errors": current["errors"]}

    for p in new:
        print(f"PROBLEM [{p['case']}] {p['subject']} {p['rule']}: {p['message']}")
    for p in known:
        print(f"already on main [{p['case']}] {p['subject']} {p['rule']}")
    for e in current["errors"][:50]:
        print(f"could not check [{e['case']}] {e['subject']}: {e['message']}")

    if args.json:
        Path(args.json).write_text(json.dumps(result, indent=1), encoding="utf-8")
    if args.summary:
        write_summary(args.summary, result)

    if current["fatal"]:
        return 2
    return 1 if new else 0


if __name__ == "__main__":
    sys.exit(main())
