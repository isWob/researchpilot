"""Offline exercise. Count dispatched research units, never model calls or tokens."""
import json

def replay(batches, parallel=2, budget=None):
    if parallel < 1 or (budget is not None and budget < 0):
        raise ValueError("Invalid dispatch limits")
    used = 0
    log = []
    for index, batch in enumerate(batches, 1):
        capacity = parallel if budget is None else min(parallel, budget-used)
        accepted = batch[:capacity]
        used += len(accepted)
        log.append(dict(round=index, accepted=accepted, skipped=batch[capacity:], total=used))
    return log

if __name__ == "__main__":
    batches = [["source", "dates", "scope"], ["compare", "verify"], ["update"]]
    for limit in (None, 3):
        print(json.dumps(dict(budget=limit, events=replay(batches,budget=limit)),indent=2))
