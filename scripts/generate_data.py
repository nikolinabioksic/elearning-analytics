import argparse
import os
import random
from datetime import datetime, timedelta, timezone

from pymongo import MongoClient

MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017")
MONGO_DB = os.getenv("MONGO_DB", "elearning_analytics")

COURSES = ["CS101", "CS102", "MATH201", "DB301", "WEB204"]
QUIZZES = {
    "CS101": ["q1", "q2", "q3"],
    "CS102": ["q1", "q2"],
    "MATH201": ["m1", "m2"],
    "DB301": ["d1", "d2", "d3"],
    "WEB204": ["w1", "w2"],
}
ASSIGNMENTS = {
    "CS101": ["a1", "a2"],
    "CS102": ["a1"],
    "MATH201": ["a1", "a2"],
    "DB301": ["a1", "a2", "a3"],
    "WEB204": ["a1", "a2"],
}


def generate(
    count: int,
    batch_size: int = 5000,
    reset: bool = False,
    inactive_ratio: float = 0.15,
    inactive_min_days: int = 20,
    inactive_max_days: int = 90,
    active_window_days: int = 14,
    seed: int | None = 42,
) -> None:
    if seed is not None:
        random.seed(seed)

    client = MongoClient(MONGO_URI)
    col = client[MONGO_DB]["activities"]

    if reset:
        col.drop()

    now = datetime.now(timezone.utc)
    users = [f"u{i}" for i in range(1, 1001)]
    inactive_count = max(1, int(len(users) * inactive_ratio))
    inactive_users = set(users[-inactive_count:])
    active_users = [u for u in users if u not in inactive_users]

    weights = [0.60, 0.25, 0.15]  # material_open, quiz_attempt, assignment_submit
    types = ["material_open", "quiz_attempt", "assignment_submit"]

    inserted = 0
    inactive_docs = 0
    while inserted < count:
        current_batch = min(batch_size, count - inserted)
        docs = []
        for _ in range(current_batch):
            course_id = random.choice(COURSES)
            act_type = random.choices(types, weights=weights, k=1)[0]

            is_inactive_user = random.random() < inactive_ratio
            if is_inactive_user:
                user_id = random.choice(tuple(inactive_users))
                ts = now - timedelta(days=random.randint(inactive_min_days, inactive_max_days))
                inactive_docs += 1
            else:
                user_id = random.choice(active_users)
                # Aktivni korisnici imaju zapise unutar promatranog razdoblja
                ts = now - timedelta(seconds=random.randint(0, active_window_days * 86400))

            doc = {
                "userId": user_id,
                "courseId": course_id,
                "type": act_type,
                "timestamp": ts,
                "durationSec": random.randint(30, 3600),
            }

            if act_type == "quiz_attempt":
                max_score = 10.0
                score = round(random.uniform(2.0, 10.0), 2)
                doc["quiz"] = {
                    "quizId": random.choice(QUIZZES[course_id]),
                    "score": score,
                    "maxScore": max_score,
                }
            elif act_type == "assignment_submit":
                doc["assignment"] = {
                    "assignmentId": random.choice(ASSIGNMENTS[course_id]),
                    "submittedLate": random.random() < 0.2,
                }

            docs.append(doc)

        col.insert_many(docs, ordered=False)
        inserted += current_batch
        print(f"Ubačeno {inserted}/{count}")

    print(
        f"Gotovo. Ukupno dokumenata: {col.count_documents({})}, "
        f"neaktivnih korisnika: {len(inactive_users)} (zapisa starijih od {inactive_min_days}d: {inactive_docs})"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=10000)
    parser.add_argument("--batch-size", type=int, default=5000)
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--inactive-ratio", type=float, default=0.15)
    parser.add_argument("--inactive-min-days", type=int, default=20)
    parser.add_argument("--inactive-max-days", type=int, default=90)
    parser.add_argument("--active-window-days", type=int, default=14)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    generate(
        count=args.count,
        batch_size=args.batch_size,
        reset=args.reset,
        inactive_ratio=args.inactive_ratio,
        inactive_min_days=args.inactive_min_days,
        inactive_max_days=args.inactive_max_days,
        active_window_days=args.active_window_days,
        seed=args.seed,
    )