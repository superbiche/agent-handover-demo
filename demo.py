#!/usr/bin/env python3
"""Four steps, no sleeping: run with `python3 demo.py`."""
from handover import Assignment, FakeClock, NaiveTask, Refused, Task, check

SOURCE = b'120\n80\n42\n'  # the thing to check


def refused(action):
    """Run something the store must refuse, and print why it did."""
    try:
        action()
    except Refused as error:
        print(f'   REFUSED  {type(error).__name__}: {error}')
    else:
        raise AssertionError('this should have been refused')


print('1. Timeout only (broken)')
clock = FakeClock()
naive = NaiveTask(clock)
naive.start('worker-a')
clock.advance(6)
naive.start('worker-b')
naive.commit('worker-b', 'total=242')
print('   t=6   worker-a timed out; worker-b took over and committed total=242')
clock.advance(3)
naive.commit('worker-a', 'total=200, from old data')
print(f'   t=9   worker-a woke up and committed too. Stored result: {naive.result}')

print('\n2. Lease + generation counter (late write refused)')
clock = FakeClock()
task = Task(clock, ttl=5)
a = task.claim('worker-a')
print(f'   t=0   {a.owner}: generation={a.generation}, lease until t={a.until}')
refused(lambda: task.claim('worker-b'))
clock.advance(6)
b = task.claim('worker-b')
print(f'   t=6   lease expired; {b.owner}: generation={b.generation}, lease until t={b.until}')
clock.advance(1)
print('   t=7   worker-a wakes up, tries to submit, then to commit')
refused(lambda: task.submit(a, b'lines=2 total=200'))
refused(lambda: task.commit(a.generation, SOURCE))

print('\n3. Verify, then commit')
task.submit(b, check(SOURCE))
generation, sha = task.commit(b.generation, SOURCE)
print(f'   OK       verifier reran the check: committed sha256:{sha[:12]} at generation={generation}')

print('\n4. A worker says no (one replacement, never a loop)')
task = Task(FakeClock())
work = Assignment(task)
work.offer('worker-c')
work.decline('worker-c')
print(f'   recorded {work.log[-1]}')
work.offer('worker-d')
lease = work.accept('worker-d')
task.submit(lease, check(SOURCE))
task.commit(lease.generation, SOURCE)
print(f'   recorded {work.log[-1]}, committed at generation={lease.generation}')

print('   Same start, but the replacement declines as well:')
work = Assignment(Task(FakeClock()))
work.offer('worker-c')
work.decline('worker-c')
work.offer('worker-d')
refused(lambda: work.decline('worker-d'))
refused(lambda: work.offer('worker-e'))
