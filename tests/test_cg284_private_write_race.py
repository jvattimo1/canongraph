"""Two writers storing the same private file at the same moment each use a temp file of their own."""
import threading

from canongraph import private_fs
from tests._calm_memory import calm_memory  # noqa: F401  (cg292: memory pressure reads "ok", not this Mac's)


def test_many_writers_of_one_file_never_lose_a_temp_file(tmp_path):
    target = tmp_path / "larch" / "record.json"
    errors = []
    start = threading.Barrier(8)

    def write(n):
        try:
            start.wait()
            for i in range(200):
                private_fs.write_private(target, f'{{"writer": {n}, "i": {i}}}')
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=write, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert target.read_text().startswith('{"writer": ')
    assert [p.name for p in target.parent.iterdir()] == ["record.json"]
    assert (target.stat().st_mode & 0o777) == 0o600
