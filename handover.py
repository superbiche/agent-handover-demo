"""Lease, generation counter and a refused late write. Python 3 standard library only."""
import hashlib
import threading
from dataclasses import dataclass


class Refused(Exception): """The store said no and recorded no result."""
class LeaseHeldError(Refused): pass
class LeaseExpiredError(Refused): pass
class StaleGenerationError(Refused): pass
class VerificationError(Refused): pass
class ExhaustedRetriesError(Refused): pass


class FakeClock:
    """Time moves only when told to, so every run is identical and instant."""
    now = 0
    def advance(self, seconds): self.now += seconds


def check(source):
    """The work itself: a deterministic check that a second party can repeat."""
    amounts = [int(line) for line in source.split()]
    return f'lines={len(amounts)} total={sum(amounts)}'.encode()


def digest(data): return hashlib.sha256(data).hexdigest()


class NaiveTask:
    """BROKEN on purpose: a timeout hands the work over, yet anyone may still write."""
    def __init__(self, clock, timeout=5):
        self.clock, self.timeout = clock, timeout
        self.owner, self.started, self.result = None, 0, ('', '')

    def start(self, worker):
        if self.owner and self.clock.now - self.started < self.timeout:
            raise LeaseHeldError(f'{self.owner} is still running')
        self.owner, self.started = worker, self.clock.now

    def commit(self, worker, result):
        self.result = (worker, result)  # no question asked: the last writer wins


@dataclass(frozen=True)
class Lease:
    owner: str
    generation: int
    until: int


class Task:
    """Each takeover increments the generation, and every write must quote the current one."""
    def __init__(self, clock, ttl=5):
        self.clock, self.ttl = clock, ttl
        self.lock = threading.Lock()  # the comparison and the write must be one atomic step
        self.generation = 0
        self.lease = self.submission = self.committed = None

    def claim(self, worker):
        with self.lock:
            if self.submission is not None:
                raise LeaseHeldError('a result is already in')
            if self.lease and self.clock.now < self.lease.until:
                raise LeaseHeldError(f'{self.lease.owner} holds the lease until t={self.lease.until}')
            self.generation += 1
            self.lease = Lease(worker, self.generation, self.clock.now + self.ttl)
            return self.lease

    def _fence(self, generation):
        if generation != self.generation:
            raise StaleGenerationError(f'expected generation {self.generation}, got {generation}')

    def submit(self, lease, artifact):
        with self.lock:
            self._fence(lease.generation)
            if lease != self.lease:
                raise Refused('this lease is not the one on record')
            if self.clock.now >= lease.until:
                raise LeaseExpiredError(f'lease ended at t={lease.until}, now t={self.clock.now}')
            self.submission, self.lease = artifact, None

    def commit(self, generation, source):
        """The verifier's step: rerun the check, compare digests, only then commit."""
        with self.lock:
            self._fence(generation)
            if self.submission is None or self.committed:
                raise Refused('nothing waiting for verification')
            submitted, expected = digest(self.submission), digest(check(source))
            if submitted != expected:
                self.submission = None  # the work is open again, for the next generation
                raise VerificationError(f'artifact {submitted[:12]} differs from the rerun {expected[:12]}')
            self.committed = (generation, submitted)
            return self.committed


class Assignment:
    """Offer, then accept or decline. Delivery is not consent; one replacement is the limit."""
    MAX_OFFERS = 2

    def __init__(self, task):
        self.task, self.log = task, []  # one record per offer

    def offer(self, worker):
        if self.log and self.log[-1]['outcome'] != 'declined':
            raise Refused('the previous offer was not declined')
        self._stop_if_exhausted()
        self.log.append({'attempt': len(self.log) + 1, 'worker': worker, 'outcome': 'offered'})
        return len(self.log)

    def accept(self, worker):
        record = self._open_offer(worker)
        lease = self.task.claim(worker)
        record['outcome'] = 'accepted'
        return lease

    def decline(self, worker):
        self._open_offer(worker)['outcome'] = 'declined'
        self._stop_if_exhausted()

    def _open_offer(self, worker):
        if not self.log or (self.log[-1]['worker'], self.log[-1]['outcome']) != (worker, 'offered'):
            raise Refused(f'no open offer for {worker}')
        return self.log[-1]

    def _stop_if_exhausted(self):
        if len(self.log) >= self.MAX_OFFERS:  # only reached once every offer was declined
            raise ExhaustedRetriesError(f'{self.MAX_OFFERS} offers declined, the workflow is stopped')
