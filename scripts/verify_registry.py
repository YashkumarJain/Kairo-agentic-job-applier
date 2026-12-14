"""Check every board in the registry against its live API and record the result.

Needs internet. Run from the jarvis-v2 folder:  python scripts/verify_registry.py
Boards that respond get verified_on=today and a job count; boards that fail are
reported (not deleted) so you can fix or remove the token by hand.
"""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from jarvis.discovery.connectors import SourceError, fetch_board  # noqa: E402
from jarvis.discovery.search import REGISTRY_PATH  # noqa: E402


def check(board):
    try:
        return board, len(fetch_board(board, "intern")), None
    except SourceError as exc:
        return board, 0, exc.category


def main():
    data = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(check, data["boards"]))
    ok = 0
    for board, count, error in results:
        if error:
            print(f"FAIL  {board['ats']:<15} {board['token']:<45} {error}")
            board["last_check"] = {"date": date.today().isoformat(), "error": error}
        else:
            ok += 1
            board["verified_on"] = date.today().isoformat()
            board["last_check"] = {"date": date.today().isoformat(), "postings": count}
            print(f"ok    {board['ats']:<15} {board['token']:<45} {count} postings")
    REGISTRY_PATH.write_text(json.dumps(data, indent=1), encoding="utf-8")
    print(f"\n{ok}/{len(results)} boards responded.")


if __name__ == "__main__":
    main()
