import dataclasses
import subprocess
import sys
import threading
import unittest
from pathlib import Path

from handover import (Assignment, ExhaustedRetriesError, FakeClock, LeaseExpiredError, LeaseHeldError, NaiveTask,
                      Refused, StaleGenerationError, Task, VerificationError, check, digest)

SOURCE = b'1\n2\n3\n'


class NaiveTimeoutTest(unittest.TestCase):
    def test_a_late_worker_overwrites_the_replacement(self):
        clock = FakeClock()
        task = NaiveTask(clock)
        task.start('a')
        clock.advance(6)
        task.start('b')
        task.commit('b', 'good')
        task.commit('a', 'stale')
        self.assertEqual(task.result, ('a', 'stale'))  # the failure this folder is about


class FencingTest(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.task = Task(self.clock, ttl=5)
        self.a = self.task.claim('a')

    def takeover(self):
        self.clock.advance(5)
        return self.task.claim('b')

    def test_a_live_lease_cannot_be_taken(self):
        self.clock.advance(4)
        with self.assertRaises(LeaseHeldError):
            self.task.claim('b')

    def test_takeover_increments_the_generation(self):
        b = self.takeover()
        self.assertEqual((self.a.generation, b.generation, b.until), (1, 2, 10))

    def test_the_late_submit_and_commit_are_refused(self):
        self.takeover()
        for write in (lambda: self.task.submit(self.a, check(SOURCE)),
                      lambda: self.task.commit(self.a.generation, SOURCE)):
            with self.assertRaisesRegex(StaleGenerationError, '^expected generation 2, got 1$'):
                write()
        self.assertIsNone(self.task.submission)
        self.assertIsNone(self.task.committed)

    def test_the_late_worker_stays_refused_after_the_replacement_committed(self):
        b = self.takeover()
        self.task.submit(b, check(SOURCE))
        done = self.task.commit(b.generation, SOURCE)
        with self.assertRaises(StaleGenerationError):
            self.task.submit(self.a, b'something else')
        self.assertEqual(self.task.committed, done)

    def test_an_expired_lease_is_refused_even_before_anyone_takes_over(self):
        self.clock.advance(5)
        with self.assertRaises(LeaseExpiredError):
            self.task.submit(self.a, check(SOURCE))

    def test_quoting_the_right_number_is_not_enough(self):
        forged = dataclasses.replace(self.a, owner='someone-else')
        with self.assertRaises(Refused):
            self.task.submit(forged, check(SOURCE))

    def test_the_verifier_reruns_the_check_before_committing(self):
        b = self.takeover()
        self.task.submit(b, check(SOURCE))
        self.assertEqual(self.task.commit(b.generation, SOURCE), (2, digest(b'lines=3 total=6')))
        with self.assertRaises(Refused):
            self.task.commit(b.generation, SOURCE)  # once

    def test_a_wrong_artifact_is_not_committed_and_the_work_reopens(self):
        self.task.submit(self.a, b'lines=3 total=7')
        with self.assertRaises(VerificationError):
            self.task.commit(self.a.generation, SOURCE)
        self.assertIsNone(self.task.committed)
        self.assertEqual(self.task.claim('b').generation, 2)

    def test_a_submitted_result_is_not_up_for_takeover(self):
        self.task.submit(self.a, check(SOURCE))
        self.clock.advance(60)
        with self.assertRaises(LeaseHeldError):
            self.task.claim('b')

    def test_concurrent_claims_give_one_lease(self):
        task, won = Task(FakeClock()), []
        start = threading.Barrier(8)

        def claim(name):
            start.wait()
            try:
                won.append(task.claim(name))
            except LeaseHeldError:
                pass

        threads = [threading.Thread(target=claim, args=(str(i),)) for i in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual((len(won), task.generation), (1, 1))


class RefusalTest(unittest.TestCase):
    def setUp(self):
        self.task = Task(FakeClock())
        self.work = Assignment(self.task)

    def test_an_offer_alone_grants_no_lease(self):
        self.work.offer('c')
        self.assertEqual((self.task.generation, self.task.lease), (0, None))

    def test_one_refusal_brings_one_replacement(self):
        self.work.offer('c')
        self.work.decline('c')
        self.assertEqual(self.work.offer('d'), 2)
        lease = self.work.accept('d')
        self.task.submit(lease, check(SOURCE))
        self.task.commit(lease.generation, SOURCE)
        self.assertEqual([r['outcome'] for r in self.work.log], ['declined', 'accepted'])

    def test_a_second_refusal_stops_the_workflow(self):
        self.work.offer('c')
        self.work.decline('c')
        self.work.offer('d')
        with self.assertRaises(ExhaustedRetriesError):
            self.work.decline('d')
        with self.assertRaises(ExhaustedRetriesError):
            self.work.offer('e')
        self.assertEqual([r['outcome'] for r in self.work.log], ['declined', 'declined'])

    def test_only_the_offered_worker_may_answer_and_only_once(self):
        self.work.offer('c')
        with self.assertRaises(Refused):
            self.work.accept('d')
        with self.assertRaises(Refused):
            self.work.offer('d')  # c has not answered
        self.work.accept('c')
        with self.assertRaises(Refused):
            self.work.decline('c')


class DemoTest(unittest.TestCase):
    def test_the_demo_runs_and_prints_the_same_thing_twice(self):
        here = Path(__file__).resolve().parent

        def run():
            return subprocess.run([sys.executable, '-B', 'demo.py'], cwd=here, check=True, capture_output=True,
                                  text=True, timeout=30).stdout

        out = run()
        self.assertEqual(out, run())
        self.assertIn('StaleGenerationError: expected generation 2, got 1', out)
        self.assertIn('ExhaustedRetriesError', out)


if __name__ == '__main__':
    unittest.main()
