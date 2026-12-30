import argparse
import csv
import json
import os
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

BASE_URL = os.getenv("API_URL", "http://localhost:8000")


def request_json(method: str, path: str, payload: dict | None = None):
    url = f"{BASE_URL}{path}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)

    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            elapsed_ms = (time.perf_counter() - t0) * 1000
            body = json.loads(resp.read().decode("utf-8"))
            x_cache = resp.headers.get("X-Cache", "")
            return resp.status, elapsed_ms, x_cache, body
    except urllib.error.HTTPError as exc:
        elapsed_ms = (time.perf_counter() - t0) * 1000
        return exc.code, elapsed_ms, "", {}


def measure_endpoint(path: str, runs: int = 10):
    times = []
    headers_seen = []
    last_body = None
    for _ in range(runs):
        status, ms, x_cache, body = request_json("GET", path)
        if status != 200:
            raise RuntimeError(f"Greška {status} na {path}")
        times.append(ms)
        headers_seen.append(x_cache)
        last_body = body

    return {
        "runs": runs,
        "p50_ms": round(statistics.median(times), 2),
        "avg_ms": round(statistics.mean(times), 2),
        "min_ms": round(min(times), 2),
        "max_ms": round(max(times), 2),
        "headers": headers_seen,
        "body": last_body,
    }


def extract_q1(body: dict) -> dict | None:
    return next((x for x in body.get("quizzes", []) if x.get("quizId") == "q1"), None)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset-size", type=int, default=10000)
    parser.add_argument("--course-id", default="CS101")
    parser.add_argument("--runs", type=int, default=10)
    parser.add_argument("--out-csv", default="docs/results/cache_benchmark.csv")
    parser.add_argument("--skip-post", action="store_true")
    args = parser.parse_args()

    q = urllib.parse.urlencode({"course_id": args.course_id})
    path_no_cache = f"/analytics/quiz-performance?{q}&bypass_cache=true"
    path_cached = f"/analytics/quiz-performance?{q}&bypass_cache=false"

    # 1. Bez predmemorije
    no_cache = measure_endpoint(path_no_cache, runs=args.runs)

    # 2. Cold (prvi poziv) + Warm (ponovljeni pozivi)
    _, cold_ms, cold_hdr, before_body = request_json("GET", path_cached)
    warm = measure_endpoint(path_cached, runs=args.runs)

    before_q1 = extract_q1(before_body)
    after_q1 = before_q1
    after_ms = 0.0
    after_hdr = ""
    inv_status = "skipped"

    # 3. Upis nove aktivnosti -> provjera invalidacije i točnosti
    if not args.skip_post:
        new_activity = {
            "userId": "u1",
            "courseId": args.course_id,
            "type": "quiz_attempt",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "durationSec": 300,
            "quiz": {"quizId": "q1", "score": 10.0, "maxScore": 10.0},
        }
        status, _, _, post_body = request_json("POST", "/activities", new_activity)
        if status != 201:
            raise RuntimeError(f"POST /activities nije uspio: {status}")
        inv_status = post_body.get("cache", "")

        _, after_ms, after_hdr, after_body = request_json("GET", path_cached)
        after_q1 = extract_q1(after_body)

    data_updated = (before_q1 != after_q1) if not args.skip_post else True

    print(f"\n=== REZULTATI (dataset={args.dataset_size}, course={args.course_id}) ===")
    print(f"NO CACHE  : avg={no_cache['avg_ms']} ms | p50={no_cache['p50_ms']} ms")
    print(f"COLD MISS : {round(cold_ms, 2)} ms (X-Cache={cold_hdr})")
    print(f"WARM HIT  : avg={warm['avg_ms']} ms | p50={warm['p50_ms']} ms (headers={set(warm['headers'])})")
    if not args.skip_post:
        print(f"AFTER POST: {round(after_ms, 2)} ms (X-Cache={after_hdr}, cache_write={inv_status})")
        print(f"q1 PRIJE  : {before_q1}")
        print(f"q1 POSLIJE: {after_q1} | data_updated={data_updated}")

    os.makedirs(os.path.dirname(args.out_csv), exist_ok=True)
    file_exists = os.path.exists(args.out_csv)
    fieldnames = [
        "timestamp_utc",
        "dataset_size",
        "course_id",
        "no_cache_avg_ms",
        "no_cache_p50_ms",
        "cold_miss_ms",
        "cold_cache_header",
        "warm_hit_avg_ms",
        "warm_hit_p50_ms",
        "cache_write_status",
        "after_post_ms",
        "after_post_cache_header",
        "q1_attempts_before",
        "q1_attempts_after",
        "q1_avg_before",
        "q1_avg_after",
        "data_updated",
    ]

    with open(args.out_csv, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if not file_exists:
            writer.writeheader()
        writer.writerow(
            {
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "dataset_size": args.dataset_size,
                "course_id": args.course_id,
                "no_cache_avg_ms": no_cache["avg_ms"],
                "no_cache_p50_ms": no_cache["p50_ms"],
                "cold_miss_ms": round(cold_ms, 2),
                "cold_cache_header": cold_hdr,
                "warm_hit_avg_ms": warm["avg_ms"],
                "warm_hit_p50_ms": warm["p50_ms"],
                "cache_write_status": inv_status,
                "after_post_ms": round(after_ms, 2),
                "after_post_cache_header": after_hdr,
                "q1_attempts_before": before_q1.get("attempts") if before_q1 else "",
                "q1_attempts_after": after_q1.get("attempts") if after_q1 else "",
                "q1_avg_before": before_q1.get("avgPct") if before_q1 else "",
                "q1_avg_after": after_q1.get("avgPct") if after_q1 else "",
                "data_updated": data_updated,
            }
        )
    print(f"Spremljeno u {args.out_csv}")


if __name__ == "__main__":
    main()