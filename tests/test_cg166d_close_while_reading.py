"""cg166d: closing the job store while other threads read it must never crash the process.

The first full-suite run with cg166's per-thread read connections died with a segmentation fault:
`close()` closed a read connection while a background thread was preparing a statement on it.
The scenario runs in a child process, so a crash fails this test instead of killing the test run.
Without the fix the child dies with SIGSEGV in about two runs of three. Invented data only."""
import subprocess
import sys
import textwrap


def test_closing_the_job_store_under_readers_does_not_crash(tmp_path):
    code = textwrap.dedent('''
        import os, sys, threading, sqlite3
        from canongraph.extraction_jobs import JobStore
        root = sys.argv[1]
        import time
        seed = JobStore(os.path.join(root, "jobs.sqlite"))
        for i in range(4000):                        # a long fetch: the window a close can land in
            seed.enqueue(f"larch-{i}.md", None)
        seed.close()
        for round_no in range(150):
            js = JobStore(os.path.join(root, "jobs.sqlite"))
            stop = threading.Event()
            started = threading.Barrier(7)
            def read():
                started.wait(10)
                i = 0
                while not stop.is_set():
                    i += 1
                    try:
                        # a statement never seen before is PREPARED on each call: the close that
                        # crashed the suite landed while another thread was preparing one
                        js._rows(f"SELECT doc_id, state, {i} AS n FROM extraction_job "
                                 f"WHERE doc_id > 'larch-{i % 4000}' ORDER BY requested_at LIMIT 50")
                    except (sqlite3.ProgrammingError, sqlite3.OperationalError):
                        return                       # closed: a clean error, never a crash
            ts = [threading.Thread(target=read) for _ in range(6)]
            for t in ts: t.start()
            started.wait(10)
            time.sleep(0.003 + 0.001 * (round_no % 9))
            js.close()                               # while the six are inside their fetches
            stop.set()
            for t in ts: t.join(20)
        print("ok")
    ''')
    r = subprocess.run([sys.executable, "-c", code, str(tmp_path)], capture_output=True, text=True,
                       timeout=240)
    assert r.returncode == 0, f"exit {r.returncode}: {r.stderr[-600:]}"
    assert r.stdout.strip().endswith("ok")

