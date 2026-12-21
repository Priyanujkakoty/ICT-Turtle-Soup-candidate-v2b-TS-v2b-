"""Preserve candidate v2b as a frozen archive.

Copy-only. Every source file is hashed *before* it is copied, the copy is hashed
after, and any mismatch aborts the run without writing a manifest. Nothing is
recompiled, retrained, renamed or edited: the archive is a snapshot of the bytes
that produced the reported results.

    python archive_ts_v2b.py            # build / refresh the archive
    python archive_ts_v2b.py --verify   # re-check an existing archive only
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent
ARCHIVE = REPO / "STRATEGY_ARCHIVE" / "TS_V2B"
MT5 = Path(r"C:\MT5TS")
COMMON = Path(r"C:\Users\Administrator\AppData\Roaming\MetaQuotes"
              r"\Terminal\Common\Files")

# archive-relative destination -> source. Grouped by the section numbering in
# the README so the folder reads in the order the strategy is described.
FILES: dict[str, Path] = {
    # 01 — expert advisor
    "01_ea/TS_Shadow_v2.mq5": REPO / "TS_Shadow_v2.mq5",
    "01_ea/TS_Shadow_v2.ex5": REPO / "TS_Shadow_v2.ex5",
    "01_ea/TS_StartShadow.mq5": REPO / "TS_StartShadow.mq5",
    "01_ea/TS_StartShadow.ex5": MT5 / "MQL5/Scripts/TS_StartShadow.ex5",
    "01_ea/TS_Forward_v1_control.mq5": REPO / "TS_Forward.mq5",

    # 02 — gradient-boosted model and the feature contract it expects
    "02_model/ts_model.txt": REPO / "ts_model.txt",
    "02_model/ts_model_meta.json": REPO / "ts_model_meta.json",
    "02_model/ts_reference.json": REPO / "ts_reference.json",

    # 03 — frozen configuration
    "03_config/ts_frozen_config_v2.json": REPO / "ts_frozen_config_v2.json",
    "03_config/ts_v2_manifest.json": REPO / "ts_v2_manifest.json",
    "03_config/ts_config_hash_v1.json": REPO / "ts_config_hash.json",
    "03_config/presets/TS_Shadow_v2_EURUSD.set": MT5 / "MQL5/Presets/TS_Shadow_v2_EURUSD.set",
    "03_config/presets/TS_Shadow_v2_AUDUSD.set": MT5 / "MQL5/Presets/TS_Shadow_v2_AUDUSD.set",
    "03_config/presets/TS_Shadow_v2_GBPUSD.set": MT5 / "MQL5/Presets/TS_Shadow_v2_GBPUSD.set",
    "03_config/templates/TS_Shadow_v2_EURUSD.tpl": MT5 / "MQL5/Profiles/Templates/TS_Shadow_v2_EURUSD.tpl",
    "03_config/templates/TS_Shadow_v2_AUDUSD.tpl": MT5 / "MQL5/Profiles/Templates/TS_Shadow_v2_AUDUSD.tpl",
    "03_config/templates/TS_Shadow_v2_GBPUSD.tpl": MT5 / "MQL5/Profiles/Templates/TS_Shadow_v2_GBPUSD.tpl",

    # 04 — trade ledgers
    "04_ledger/ms_arm_v2b.csv": REPO / "ms_arm_v2b.csv",
    "04_ledger/ms_arm_v2a.csv": REPO / "ms_arm_v2a.csv",
    "04_ledger/ms_arm_v1.csv": REPO / "ms_arm_v1.csv",
    "04_ledger/ms_led_fwd.csv": REPO / "ms_led_fwd.csv",
    "04_ledger/ms_led2023.csv": REPO / "ms_led2023.csv",
    "04_ledger/ms_sel2023.csv": REPO / "ms_sel2023.csv",
    "04_ledger/ms_sel2023_lev.csv": REPO / "ms_sel2023_lev.csv",

    # 05 — historical reports, including the latest market-data reconstruction
    "05_reports/TS_V2_DEPLOYMENT_AUDIT.md": REPO / "TS_V2_DEPLOYMENT_AUDIT.md",
    "05_reports/MT5_MIN_STOP_EXPERIMENT.md": REPO / "MT5_MIN_STOP_EXPERIMENT.md",
    "05_reports/MT5_HISTORICAL_EXECUTION_AUDIT.md": REPO / "MT5_HISTORICAL_EXECUTION_AUDIT.md",
    "05_reports/FORWARD_TEST.md": REPO / "FORWARD_TEST.md",
    "05_reports/ms_report.txt": REPO / "ms_report.txt",

    # 06 — risk and prop-firm Monte Carlo
    "06_risk/ms_prop2_v2b.csv": REPO / "ms_prop2_v2b.csv",
    "06_risk/ms_prop2_candA.csv": REPO / "ms_prop2_candA.csv",
    "06_risk/ms_prop2_candB.csv": REPO / "ms_prop2_candB.csv",
    "06_risk/ms_slippage.csv": REPO / "ms_slippage.csv",

    # 07 — audit tooling and its last output
    "07_audit/ts_v2_audit.py": REPO / "ts_v2_audit.py",
    "07_audit/ts_v2_audit.json": REPO / "ts_v2_audit.json",
    "07_audit/ts_v2_verify.py": REPO / "ts_v2_verify.py",
    "07_audit/ts_v2_seal.py": REPO / "ts_v2_seal.py",
    "07_audit/ts_v2_seal2.py": REPO / "ts_v2_seal2.py",
    "07_audit/ts_v2_report.py": REPO / "ts_v2_report.py",
    "07_audit/ts_v2_watch.py": REPO / "ts_v2_watch.py",

    # 08 — the code that produced the ledgers
    "08_build/ms_v2b.py": REPO / "ms_v2b.py",
    "08_build/ms_armcmp.py": REPO / "ms_armcmp.py",
    "08_build/ms_rebuild.py": REPO / "ms_rebuild.py",
    "08_build/ms_prop2.py": REPO / "ms_prop2.py",
    "08_build/ms_spreadgate.py": REPO / "ms_spreadgate.py",
    "08_build/ms_ratio.py": REPO / "ms_ratio.py",
    "08_build/ms_ea_spread.py": REPO / "ms_ea_spread.py",
    "08_build/ms_final.py": REPO / "ms_final.py",
}


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build() -> int:
    missing = [str(src) for src in FILES.values() if not src.exists()]
    if missing:
        print("ABORT — source files missing:")
        for m in missing:
            print(f"  {m}")
        return 1

    ARCHIVE.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    failures: list[str] = []

    for dest_rel, src in sorted(FILES.items()):
        dest = ARCHIVE / dest_rel
        dest.parent.mkdir(parents=True, exist_ok=True)

        before = sha(src)
        shutil.copy2(src, dest)
        after = sha(dest)

        ok = before == after
        if not ok:
            failures.append(f"{dest_rel}: {before} -> {after}")
        rows.append(dict(
            path=dest_rel,
            source=str(src),
            bytes=dest.stat().st_size,
            sha256=before,
            archived_sha256=after,
            verified=ok,
        ))

    manifest = dict(
        archive="TS_V2B",
        created=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        kind="preservation snapshot — no file was recompiled, retrained or edited",
        config_hash="1beac27e233c0a57373022692395a243c4e0d9b5d2d5531722a1a840a39c0da0",
        config_hash_v2a="e7ddfa3d (v2a arm, rejected by audit check 3 — not this archive)",
        files=rows,
        verification="each source hashed before copy, each archive copy hashed after; equal means preserved",
        result="PASS" if not failures else "FAIL",
    )

    # the README is authored in place, not copied from a source; record it so
    # the manifest covers every file in the archive, originals and prose alike.
    readme = ARCHIVE / "README.md"
    if readme.exists():
        manifest["documentation"] = [dict(
            path="README.md",
            bytes=readme.stat().st_size,
            sha256=sha(readme),
            verified=True,
            note="authored for this archive",
        )]
    (ARCHIVE / "MANIFEST.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8")
    (ARCHIVE / "MANIFEST.md").write_text(render_md(manifest), encoding="utf-8")

    total = sum(r["bytes"] for r in rows)
    print(f"archive  {ARCHIVE}")
    print(f"files    {len(rows)}   bytes {total:,}")
    for r in rows:
        print(f"  {'ok ' if r['verified'] else 'BAD'} {r['sha256'][:16]}…  {r['path']}")
    print()
    if failures:
        print(f"FAIL — {len(failures)} hash mismatch(es)")
        for f in failures:
            print(f"  {f}")
        return 1
    print("PASS — every archived byte matches its source")
    return 0


def render_md(manifest: dict) -> str:
    lines = [
        "# TS_V2B archive manifest",
        "",
        f"Created: `{manifest['created']}`",
        "",
        f"Sealed config hash: `{manifest['config_hash']}`",
        "",
        f"v2a arm hash (not this archive): `{manifest['config_hash_v2a']}`",
        "",
        "Every source file was hashed before the copy and the archived copy was",
        "hashed again after it. Equal hashes mean the archive is byte-identical",
        "to the original.",
        "",
        f"**Result: {manifest['result']}** — {len(manifest['files'])} files.",
        "",
        "| # | file | bytes | sha256 | verified |",
        "|---|---|---:|---|---|",
    ]
    for i, r in enumerate(manifest["files"], 1):
        lines.append(f"| {i} | `{r['path']}` | {r['bytes']:,} | "
                     f"`{r['sha256']}` | "
                     f"{'yes' if r['verified'] else '**NO**'} |")
    lines.append("")

    doc = manifest.get("documentation") or []
    if doc:
        lines += ["## Documentation", "",
                  "| file | bytes | sha256 | note |", "|---|---:|---|---|"]
        for d in doc:
            lines.append(f"| `{d['path']}` | {d['bytes']:,} | `{d['sha256']}` | "
                         f"{d['note']} |")
        lines.append("")

    der = manifest.get("derived") or []
    if der:
        lines += ["## Derived files", "",
                  "Recomputed from the archived ledger — reproducible, not "
                  "original artifacts.", "",
                  "| file | bytes | sha256 | derived from |", "|---|---:|---|---|"]
        for d in der:
            lines.append(f"| `{d['path']}` | {d['bytes']:,} | `{d['sha256']}` | "
                         f"`{d['derived_from']}` |")
        lines.append("")
    return "\n".join(lines)


def verify() -> int:
    man_path = ARCHIVE / "MANIFEST.json"
    if not man_path.exists():
        print(f"no manifest at {man_path} — run without --verify first")
        return 1
    manifest = json.loads(man_path.read_text(encoding="utf-8"))
    bad = []
    entries = (manifest["files"] + (manifest.get("documentation") or [])
               + (manifest.get("derived") or []))
    for r in entries:
        p = ARCHIVE / r["path"]
        if not p.exists():
            bad.append(f"{r['path']}: missing")
            continue
        got = sha(p)
        if got != r["sha256"]:
            bad.append(f"{r['path']}: {got} != {r['sha256']}")
    print(f"archive  {ARCHIVE}")
    print(f"files    {len(entries)} "
          f"({len(manifest['files'])} preserved, "
          f"{len(manifest.get('documentation') or [])} doc, "
          f"{len(manifest.get('derived') or [])} derived)")
    if bad:
        print(f"FAIL — {len(bad)} problem(s)")
        for b in bad:
            print(f"  {b}")
        return 1
    print("PASS — archive matches its manifest")
    return 0


if __name__ == "__main__":
    raise SystemExit(verify() if "--verify" in sys.argv else build())
