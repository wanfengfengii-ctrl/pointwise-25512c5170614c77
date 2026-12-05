import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event, Lock
from urllib.parse import urlsplit

from tests.support import Rehearsal, origin_ids


class HttpGate:
    def __init__(self, method, path, phase, status):
        self.method = method
        self.path = path
        self.phase = phase
        self.status = status
        self.reached = Event()
        self.released = Event()
        self.lock = Lock()
        self.dropped = False

    def wait(self):
        if not self.reached.wait(4):
            raise TimeoutError(f"HTTP gate not reached: {self.method} {self.path}")

    def release(self):
        self.released.set()

    def drop(self):
        if self.phase != "response":
            raise ValueError("only a response can be dropped")
        self.dropped = True
        self.release()

    def pause_once(self, method, path, status=None):
        if (method, urlsplit(path).path) != (self.method, self.path):
            return False
        if self.status is not None and self.status != status:
            return False
        with self.lock:
            if self.reached.is_set():
                return False
            self.reached.set()
        if not self.released.wait(10):
            raise TimeoutError(f"HTTP gate not released: {self.method} {self.path}")
        return self.dropped


@contextmanager
def intercept_http(server, method, path, *, phase="response", status=None):
    if phase not in ("request", "response") or (phase == "request" and status is not None):
        raise ValueError("status filtering is available for response gates only")
    gate = HttpGate(method, path, phase, status)
    original = server.RequestHandlerClass

    class GatedHandler(original):
        def dispatch(self, method, parts, body):
            if phase == "request":
                gate.pause_once(method, self.path)
            return super().dispatch(method, parts, body)

        def send_json(self, response_status, payload):
            if phase == "response" and gate.pause_once(self.command, self.path, response_status):
                self.close_connection = True
                return
            super().send_json(response_status, payload)

    server.RequestHandlerClass = GatedHandler
    try:
        yield gate
    finally:
        gate.release()
        server.RequestHandlerClass = original


def prepare_withdrawal_recordings(station):
    for track, source, samples in (("A", "a", [-30, 30]), ("B", "b", [80, 120])):
        station.program.post("/tracks", {"track": track})
        station.record(track, source, 1, samples)
    station.revision("both", ["A", "B"], 1, 2)
    station.revision("saturated", ["A", "B"], 2, 2)
    station.revision("other", ["B"], 1, 2)
    return {
        "both": station.release("both", "rel"),
        "saturated": station.release("saturated", "rel-saturated"),
        "other": station.release("other", "rel-other"),
    }


def main():
    with Rehearsal() as station:
        editions = prepare_withdrawal_recordings(station)
        release_id = editions["both"]
        frozen = station.program.get(f"/releases/{release_id}")["beats"]
        assert [beat["sample"] for beat in frozen] == [50, 100]
        station.load_air(release_id, "r")
        first_r = station.air_play(1, "r-1", "r")
        with ThreadPoolExecutor(max_workers=1) as pool:
            with intercept_http(station.air.server, "POST", "/air-loads", status=200) as gate:
                future = pool.submit(station.load_air, release_id, "s")
                gate.wait()
                assert not future.done()
                r_pos = station.air.get("/air-runs/r/position")["next_beat"]
                s_pos = station.air.get("/air-runs/s/position")["next_beat"]
                assert (r_pos, s_pos) == (2, 1)
                gate.release()
                assert future.result(timeout=5)["run_id"] == "s"
        first_s = station.air_play(1, "s-1", "s")
        assert [first_r["sample"], first_s["sample"]] == [50, 50]
        for run_id in ("r", "s"):
            last = station.air_play(2, f"{run_id}-2", run_id)
            assert (last["sample"], origin_ids(last)) == (100, ["a", "b"])
        report_id = station.closeout("close-r", "r")
        uses = station.archive.get(f"/reports/{report_id}/origins/a")["uses"]
        assert [item["beat"] for item in uses] == [1, 2]
        print(json.dumps({"positions_during_load_reply": [r_pos, s_pos],
                          "public_sample": last["sample"], "public_origins": origin_ids(last),
                          "a_uses": [item["beat"] for item in uses]}, sort_keys=True))


if __name__ == "__main__":
    main()
