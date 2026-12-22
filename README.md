# A worker stops halfway through a check. Who may finish it?

A timeout lets a second worker start. It does not stop the first one, which may wake up later and write over the second one's result. This folder reproduces that, then refuses the late write.

Python 3 standard library only, tested with 3.12, 3.13 and 3.14. It runs offline. A fake clock makes every run instant and identical.

```sh
python3 demo.py
python3 -m unittest -v
```

## Walkthrough

| Step | What happens | What to look for |
| --- | --- | --- |
| 1. Timeout only | Worker A stalls, worker B takes over and commits, A wakes up and commits too. | B's result is gone. |
| 2. Lease and generation | A holds generation 1 until t=5. After expiry B takes generation 2. A wakes up and writes. | `StaleGenerationError: expected generation 2, got 1` |
| 3. Verify, then commit | B submits an artifact. A verifier reruns the same deterministic check and compares SHA-256 digests. | Committed at generation 2, only if the digests match. |
| 4. Refusal | A worker declines an offer. One replacement is offered the work. A second refusal stops it. | `attempt: 2`, then `ExhaustedRetriesError` |

## The rule

- **The lease expiry says when someone else may take over.** It says nothing about the old worker, which may still be running.
- **The generation number says who may still write.** Every takeover increments it. The store compares it on every write and refuses an older one.
- **The comparison and the write are one atomic step.** Here a lock does that. In a database it is a conditional update, followed by a check that one row changed:

  ```sql
  UPDATE task SET result = :result WHERE id = :id AND generation = :generation;
  ```

- **A submitted result is not committed yet.** Someone other than its author reruns the check. A mismatch reopens the work at the next generation.
- **Receiving work is not accepting it.** Only acceptance grants a lease. The store records each refusal and allows a single replacement.

## Limits

- It is one process with objects in memory. It has no persistence, network, crash recovery or distributed clock.
- It protects only writes that go through the store. A late worker can still send an email or call an API, unless that target checks the generation too.
- It refuses the old worker's write. It does not stop the old worker from running or spending.
- `generation` is not authentication. It assumes workers are slow or confused, not hostile.
- Verification by rerun works because this check is deterministic. Work that is not needs another way to be judged.
- It gives no figure for recovery time or availability.

## Files

- `handover.py`: the broken version, the fenced store and the offer log.
- `demo.py`: the four steps.
- `test_handover.py`: each refusal above, plus eight threads claiming at once.
