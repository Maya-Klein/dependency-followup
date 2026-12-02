"""Load a topic with a saved analysis into the local database, with no API call.

    python -m scripts.load_sample --topics 3,5,6 [--stamp 20261118-085516] [--run 1]

The topic comes from scripts/topicN/topicN_updates.md and the analysis from a real
run in scripts/topicN/eval/. No other file is read. It only adds rows, to
DATABASE_URL (default data/app.db). Dates move by the same shift as in the seed.
"""

import argparse
import os
import sys

from dotenv import load_dotenv

from app.core.deadlines import today_in_israel
from app.storage.db import DEFAULT_DATABASE_URL, get_engine
from scripts.eval_topics import parse_topics_arg
from scripts.seed import FINAL_STAMP, load_sample, read_sample

__all__ = ["FINAL_STAMP", "load_sample", "main", "read_sample"]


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
