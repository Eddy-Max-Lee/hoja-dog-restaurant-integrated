#!/usr/bin/env python3
"""Bounded, idempotent cleanup for expired shared provider cache rows."""

import argparse

from hoja_place_core.database import connect_from_environment
from hoja_place_core.repository import PlaceRepository


DEFAULT_BATCH_SIZE = 1000
DEFAULT_MAX_BATCHES = 10


def main(batch_size=DEFAULT_BATCH_SIZE, max_batches=DEFAULT_MAX_BATCHES) -> int:
    batch_size = int(batch_size)
    max_batches = int(max_batches)
    if batch_size <= 0 or max_batches <= 0:
        raise ValueError("batch_size and max_batches must be positive")

    connection = connect_from_environment()
    deleted = 0
    try:
        repository = PlaceRepository(connection)
        for _ in range(max_batches):
            count = repository.purge_expired_provider_cache(limit=batch_size)
            deleted += count
            if count < batch_size:
                break
        connection.commit()
        print(f"expired_provider_cache_deleted={deleted}")
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
    return 0


def _parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    parser.add_argument("--max-batches", type=int, default=DEFAULT_MAX_BATCHES)
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    raise SystemExit(main(batch_size=args.batch_size, max_batches=args.max_batches))
