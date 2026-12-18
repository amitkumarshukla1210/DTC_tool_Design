"""Root cause (flow check sheet_multistage, 18 Dec 2026): the FEA was asked for while the auto re-run had already queued the
same part's FEA job. sim_jobs.start() then returned the queued job through _public(), which took the job lock start() already
held: a plain Lock waited for itself for ever and the server hung (no CPU, no solver, one hour). The same part and kind asked
for twice now gives back the running job at once."""
import threading

from backend.app import sim_jobs


def test_asking_for_a_running_job_again_returns_it_and_does_not_hang():
    release = threading.Event()
    first = sim_jobs.start(987654, "fea", lambda progress: release.wait(30) and None)
    got = {}
    t = threading.Thread(target=lambda: got.update(sim_jobs.start(987654, "fea", lambda progress: None)), daemon=True)
    t.start()
    t.join(5)
    alive = t.is_alive()
    release.set()
    assert not alive, "the second start of the same job hung (lock taken twice)"
    assert got["id"] == first["id"] and got["status"] in ("queued", "running")
    # the job list is still served (latest / get take the same lock)
    assert sim_jobs.latest(987654, "fea")["id"] == first["id"]
    assert sim_jobs.wait(first["id"], 30)["status"] == "done"
