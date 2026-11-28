"""Reproducible end-to-end benchmark for the deployed Azure payroll workflow."""

from __future__ import annotations

import argparse
import csv
import json
import os
import random
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from azure.storage.blob import BlobServiceClient


FIELDNAMES = [
    "environment", "configuration", "workload_size", "repetition", "seed",
    "batch_id", "start_time_utc", "http_status", "submission_duration_s",
    "accepted", "expected_employees", "completed_employees",
    "completion_rate_pct", "end_to_end_duration_s",
    "throughput_employees_per_s", "timed_out", "error", "region", "notes",
]


def employees_for(size: int, seed: int, trial: int) -> list[dict[str, object]]:
    rng = random.Random(seed + (size * 1000) + trial)
    employees = []
    for index in range(1, size + 1):
        employees.append({
            "employee_id": f"EMP{index:04d}",
            "hours_worked": rng.randint(20, 40),
            "overtime_hours": rng.randint(0, 10),
            "hourly_rate": round(rng.uniform(10, 35), 2),
            "bonus": round(rng.uniform(0, 250), 2),
            "allowance": round(rng.uniform(0, 100), 2),
        })
    return employees


def submit(url: str, payload: dict[str, object]) -> tuple[str, float, str]:
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError(
            "PAYROLL_FUNCTION_URL must be a complete HTTPS URL copied from "
            "the deployed function's Get Function URL action."
        )
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            response.read()
            return str(response.status), time.perf_counter() - started, ""
    except urllib.error.HTTPError as error:
        return str(error.code), time.perf_counter() - started, f"HTTP status {error.code}"
    except urllib.error.URLError as error:
        return "", time.perf_counter() - started, (
            f"Network error contacting {parsed.hostname}: {error.reason}"
        )


def completed_ids(container, batch_id: str) -> set[str]:
    prefix = f"{batch_id}/"
    return {
        Path(blob.name).stem
        for blob in container.list_blobs(name_starts_with=prefix)
        if blob.name.endswith(".json")
    }


def wait_for_results(container, batch_id: str, expected_ids: set[str],
                     timeout: float, poll_interval: float) -> tuple[float, set[str], bool]:
    started = time.perf_counter()
    while True:
        found = completed_ids(container, batch_id)
        if expected_ids.issubset(found):
            return time.perf_counter() - started, found, False
        elapsed = time.perf_counter() - started
        if elapsed >= timeout:
            return elapsed, found, True
        time.sleep(poll_interval)


def run(args: argparse.Namespace) -> Path:
    function_url = os.environ.get("PAYROLL_FUNCTION_URL")
    storage_connection = os.environ.get("PAYROLL_STORAGE_CONNECTION")
    if not function_url or not storage_connection:
        raise RuntimeError(
            "Set PAYROLL_FUNCTION_URL and PAYROLL_STORAGE_CONNECTION before running."
        )

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    raw_path = output_dir / f"{args.name}_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.csv"
    service = BlobServiceClient.from_connection_string(storage_connection)
    container = service.get_container_client("payroll-results")

    with raw_path.open("x", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDNAMES)
        writer.writeheader()
        for size in args.sizes:
            for trial in range(1, args.repeats + 1):
                batch_id = f"PAY-{datetime.now(timezone.utc):%Y%m%d%H%M%S}-{size}-{trial}-{uuid4().hex[:8]}"
                employees = employees_for(size, args.seed, trial)
                expected_ids = {str(employee["employee_id"]) for employee in employees}
                started_utc = datetime.now(timezone.utc).isoformat()
                overall_start = time.perf_counter()
                http_status = ""
                submission_s = ""
                error = ""
                completed = set()
                timed_out = False
                try:
                    http_status, submission_s, submit_error = submit(
                        function_url, {"batch_id": batch_id, "employees": employees}
                    )
                    if http_status != "202":
                        error = submit_error or f"HTTP status {http_status}"
                    else:
                        _, completed, timed_out = wait_for_results(
                            container, batch_id, expected_ids, args.timeout, args.poll_interval
                        )
                        if timed_out:
                            error = "Result polling timeout"
                except Exception as exc:
                    error = f"{type(exc).__name__}: {exc}"
                end_to_end_s = time.perf_counter() - overall_start
                completed_count = len(expected_ids.intersection(completed))
                row = {
                    "environment": "azure",
                    "configuration": args.configuration,
                    "workload_size": size,
                    "repetition": trial,
                    "seed": args.seed,
                    "batch_id": batch_id,
                    "start_time_utc": started_utc,
                    "http_status": http_status,
                    "submission_duration_s": submission_s,
                    "accepted": http_status == "202",
                    "expected_employees": size,
                    "completed_employees": completed_count,
                    "completion_rate_pct": round(completed_count / size * 100, 4),
                    "end_to_end_duration_s": round(end_to_end_s, 4),
                    "throughput_employees_per_s": round(completed_count / end_to_end_s, 4)
                    if end_to_end_s else 0,
                    "timed_out": timed_out,
                    "error": error,
                    "region": args.region,
                    "notes": "warmup; exclude from analysis" if args.warmup else "",
                }
                writer.writerow(row)
                handle.flush()
                print(
                    f"{size} employees, trial {trial}: HTTP {http_status or 'error'}, "
                    f"{completed_count}/{size} completed, {end_to_end_s:.3f}s"
                )
    print(f"Raw trial data saved to {raw_path}")
    return raw_path


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser()
    result.add_argument("--sizes", nargs="+", type=int, required=True)
    result.add_argument("--repeats", type=int, default=3)
    result.add_argument("--seed", type=int, default=3212)
    result.add_argument("--name", default="azure_trials")
    result.add_argument("--configuration", default="primary")
    result.add_argument("--region", default="unknown")
    result.add_argument("--timeout", type=float, default=600)
    result.add_argument("--poll-interval", type=float, default=0.5)
    result.add_argument("--output-dir", default="experiment_results/raw")
    result.add_argument("--warmup", action="store_true")
    return result


if __name__ == "__main__":
    run(parser().parse_args())
