"""Bounded execution and persistent per-project progress."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import closing, contextmanager
from pathlib import Path
from time import sleep

import psutil


def cpu_workers():
    """Leave one CPU free when possible."""
    count = getattr(os, "process_cpu_count", os.cpu_count)()
    return max(1, min(8, (count or 2) - 1))


def workers():
    """Budget roughly 2 GiB per concurrent tile process."""
    return max(1, min(cpu_workers(), psutil.virtual_memory().available // (2**31)))


def execute(args, log, *, cwd=None, stdin=None):
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("ab") as stream:
        stream.write((json.dumps([str(a) for a in args]) + "\n").encode())
        stream.flush()
        result = subprocess.run(
            args,
            check=False,
            cwd=cwd,
            input=stdin,
            text=True,
            stdout=stream,
            stderr=subprocess.STDOUT,
        )
    if result.returncode:
        raise RuntimeError(f"{args[0]} exited with code {result.returncode}. See {log}")


def stamp(path):
    path = Path(path)
    stat = path.stat()
    return [str(path), stat.st_size, stat.st_mtime_ns]


@contextmanager
def journal(root):
    with closing(sqlite3.connect(root / "progress.sqlite")) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS jobs (
            stage TEXT, tile INTEGER, state TEXT, inputs TEXT, outputs TEXT, detail TEXT,
            PRIMARY KEY(stage,tile))""")
        db.execute("CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY,value TEXT)")
        db.commit()
        yield db


def remember(db, name, value):
    with db:
        db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (name, json.dumps(value)))


def recall(db, name, default=None):
    row = db.execute("SELECT value FROM meta WHERE name=?", (name,)).fetchone()
    return json.loads(row[0]) if row else default


def run_tasks(
    db,
    stage,
    ids,
    job,
    signature,
    output,
    *,
    max_workers=None,
    resume=False,
    retry_failed=False,
    retries=0,
    report=None,
):
    """Only the main thread touches SQLite. A job publishes its file before completion."""
    limit = workers() if max_workers is None else max_workers
    if limit < 1 or retries < 0:
        raise ValueError("Workers must be positive and retries nonnegative")
    if not ids:
        raise ValueError("No tiles to process")
    results = Counter()
    pending = {}
    errors = []
    work = iter(ids)

    def save(tile, state, inputs="", outputs="", detail=""):
        with db:
            if stage == "tile3d" and state in {"running", "failed"}:
                db.execute("DELETE FROM jobs WHERE stage='reconstruct' AND tile=?", (tile,))
            db.execute(
                "INSERT OR REPLACE INTO jobs VALUES (?,?,?,?,?,?)",
                (stage, tile, state, inputs, outputs, detail),
            )

    def fail(tile, exc):
        save(tile, "failed", detail=str(exc))
        results["failed"] += 1
        errors.append(f"tile {tile}: {exc}")

    def attempt(tile):
        for number in range(retries + 1):
            try:
                return job(tile)
            except (RuntimeError, OSError):
                if number == retries:
                    raise
                sleep(min(2**number, 8))

    with ThreadPoolExecutor(max_workers=limit) as pool:
        while True:
            while len(pending) < limit:
                tile = next(work, None)
                if tile is None:
                    break
                row = db.execute(
                    "SELECT state,inputs,outputs FROM jobs WHERE stage=? AND tile=?", (stage, tile)
                ).fetchone()
                if retry_failed and (not row or row[0] != "failed"):
                    results["skipped"] += 1
                    continue
                try:
                    inputs = json.dumps(signature(tile), sort_keys=True)
                    if (
                        resume
                        and row
                        and row[:2] == ("complete", inputs)
                        and output(tile).is_file()
                        and row[2] == json.dumps(stamp(output(tile)))
                    ):
                        results["skipped"] += 1
                        continue
                    save(tile, "running", inputs)
                    pending[pool.submit(attempt, tile)] = (tile, inputs)
                except Exception as exc:  # noqa: BLE001 - record each worker failure and raise a summary
                    fail(tile, exc)
            if not pending:
                break
            for future in wait(pending, return_when=FIRST_COMPLETED).done:
                tile, inputs = pending.pop(future)
                try:
                    detail = future.result()
                    save(
                        tile, "complete", inputs, json.dumps(stamp(output(tile))), str(detail or "")
                    )
                    results["complete"] += 1
                except Exception as exc:  # noqa: BLE001 - record each worker failure and raise a summary
                    fail(tile, exc)
            if report:
                report(stage, sum(results.values()), len(ids))
    summary = f"{stage} finished with {results['complete']} completed, {results['skipped']} skipped and {results['failed']} failed"
    if errors:
        raise RuntimeError(summary + "\n" + "\n".join(errors[:10]))
    return summary
