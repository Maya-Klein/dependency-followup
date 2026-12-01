"""Load a topic with a saved analysis into the local database, with no API call.

    python -m scripts.load_sample --topics 3,5,6 [--stamp 20261118-085516] [--run 1]

The topic comes from scripts/topicN/topicN_updates.md and the analysis from a real
run in scripts/topicN/eval/. No other file is read. It only adds rows, to
DATABASE_URL (default data/app.db). Dates move by the same shift as in the seed.
"""

import argparse
import json
import os
import sys

from dotenv import load_dotenv

from app.core.deadlines import today_in_israel
from app.storage.db import DEFAULT_DATABASE_URL, get_engine
from app.storage.repository import add_analysis, get_topic
from scripts.eval_topics import DEFAULT_TODAY, ROOT, load_topic, parse_topics_arg
from scripts.seed import insert_topic, scenario_title

FINAL_STAMP = "20261118-085516"  # the first stamp of the reported round (scripts/EVAL_RUNS.md)


class SampleError(ValueError):
    """The run file cannot be loaded with this topic."""


def _referenced_ids(result):
    """Every update number that the saved analysis points at."""
    findings = [f for row in result["items"] for f in row["findings"]]
    ids = {f["update_id"] for f in findings}
    ids.update(i for f in findings for i in f["also_in_earlier"])
    ids.update(w["update_id"] for w in result["injection_warnings"])
    ids.update(w["update_id"] for w in result["direction_warnings"])
    ids.update(pair[0] for pair in result["not_read"])
    return ids


def read_sample(name, stamp, run):
    """Returns (topic, title, result), checked. Writes nothing."""
    topic = load_topic(name)
    path = ROOT / "scripts" / name / "eval" / f"{name}_run{run}_{stamp}.json"
    if not path.is_file():
        raise SampleError(f"{name}: {path} does not exist")
    saved = json.loads(path.read_text(encoding="utf-8"))
    if not saved.get("ok"):
        raise SampleError(f"{name}: {path.name} is a failed run")
    unknown = _referenced_ids(saved["result"]) - {u.id for u in topic.updates}
    if unknown:
        raise SampleError(f"{name}: {path.name} points at updates that are not in the topic: {sorted(unknown)}")
    return topic, scenario_title(name), saved["result"]


def _remap(result, ids):
    """The result with the file's update numbers replaced by database ids.

    The dates inside not_read and direction_warnings stay as saved; the screen takes
    dates from the stored updates.
    """
    return {
        **result,
        "items": [
            {
                **row,
                "findings": [
                    {**f, "update_id": ids[f["update_id"]], "also_in_earlier": [ids[i] for i in f["also_in_earlier"]]}
                    for f in row["findings"]
                ],
            }
            for row in result["items"]
        ],
        "injection_warnings": [{**w, "update_id": ids[w["update_id"]]} for w in result["injection_warnings"]],
        "direction_warnings": [{**w, "update_id": ids[w["update_id"]]} for w in result["direction_warnings"]],
        "not_read": [[ids[number], entry_date] for number, entry_date in result["not_read"]],
    }


def load_sample(engine, sample, today):
    """Insert one checked sample from read_sample. Returns the topic id."""
    topic, title, result = sample
    topic_id, ids = insert_topic(engine, topic, title, today - DEFAULT_TODAY)
    stored = get_topic(engine, topic_id)
    result = _remap(result, ids)
    meta = result.pop("meta")
    our_side = ", ".join(topic.our_side)
    add_analysis(engine, topic_id, result, meta, our_side, ids.values(), stored["required_outcome"], stored["due_date"])
    return topic_id


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--topics", required=True, help='for example "3,5,6"')
    parser.add_argument("--stamp", default=FINAL_STAMP)
    parser.add_argument("--run", type=int, default=1)
    args = parser.parse_args(argv)
    load_dotenv()  # the same DATABASE_URL the app would use
    try:
        # Everything is read and checked before the first write
        samples = [read_sample(name, args.stamp, args.run) for name in parse_topics_arg(args.topics)]
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    engine = get_engine(os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL))
    for sample in samples:
        print(f"{sample[0].name}: loaded as topic {load_sample(engine, sample, today_in_israel())}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
