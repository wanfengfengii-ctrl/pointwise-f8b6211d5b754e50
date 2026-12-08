"""Run the station services and exercise soundcheck through their HTTP interfaces."""
import argparse
import json
import os
import select
import signal
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from http.client import HTTPConnection, HTTPException, RemoteDisconnected
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from urllib.parse import urlsplit

from station.archive.service import serve_archive
from station.db import Problem
from station.http import JsonHandler, StationServer
from station.program.service import serve_program
from tests.support import RunningService

SIDES = ("air", "monitor")
PERMITS = "/soundcheck/permits"
APPLY = "/soundcheck/apply"
RECONCILE = "/soundcheck/reconcile"
HOP_HEADERS = {"connection", "content-length", "host", "keep-alive", "transfer-encoding"}


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def exchange(url, method, path, data=None, headers=None):
    connection = HTTPConnection(urlsplit(url).netloc, timeout=8)
    try:
        connection.request(method, path, data, headers or {})
        response = connection.getresponse()
        return response.status, response.getheaders(), response.read()
    finally:
        connection.close()


class Relay(JsonHandler):
    def forward(self):
        if self.server.blocked or self.server.target is None:
            self.send_json(503, {"error": "rehearsal_link_down"})
            return
        size = int(self.headers.get("Content-Length", "0"))
        data = self.rfile.read(size) if size else None
        headers = {key: val for key, val in self.headers.items() if key.lower() not in HOP_HEADERS}
        try:
            status, reply_headers, raw = exchange(
                self.server.target, self.command, self.path, data, headers
            )
        except (HTTPException, OSError):
            self.send_json(503, {"error": "rehearsal_upstream_unavailable"})
            return
        if status == 200 and self.path == self.server.drop_path:
            self.server.drop_path = None
            self.server.dropped = raw
            self.close_connection = True
            return
        self.send_response(status)
        for key, val in reply_headers:
            if key.lower() not in HOP_HEADERS | {"date", "server"}:
                self.send_header(key, val)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    do_GET = forward
    do_POST = forward


def stop_process(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
    process.stdout.close()


class Lab:
    def __init__(self, root, cleanup):
        self.root = root
        self.cleanup = cleanup
        self.urls = {}
        self.processes = {}
        self.relays = {}
        self.urls["program"] = self.thread(serve_program(self.db("program"))).url
        for side in SIDES:
            relay = StationServer(0, Relay, self.db(side))
            relay.target = relay.drop_path = relay.dropped = None
            relay.blocked = False
            self.relays[side] = self.thread(relay)
        for side in SIDES:
            self.reopen(side)
        self.urls["archive"] = self.thread(serve_archive(
            self.db("archive"), self.db("program"), self.db("air"), self.db("monitor")
        )).url

    def thread(self, server):
        service = RunningService(server)
        self.cleanup.callback(service.stop)
        return service

    def db(self, service):
        return self.root / (service + ".sqlite")

    def stop(self, side):
        self.relays[side].server.target = None
        stop_process(self.processes.pop(side))
        del self.urls[side]

    def reopen(self, side):
        if side in self.processes:
            self.stop(side)
        peer = SIDES[1 - SIDES.index(side)]
        env = dict(os.environ, STATION_SOUNDCHECK_PEER_URL=self.relays[peer].url)
        argv = [sys.executable, "-B", "-m", "station", side, "--database", str(self.db(side)),
                "--program-url", self.urls["program"], "--port", "0"]
        process = subprocess.Popen(argv, stdout=subprocess.PIPE, env=env)
        self.cleanup.callback(stop_process, process)
        require(select.select([process.stdout], [], [], 8)[0], f"{side} startup timed out")
        url = process.stdout.readline().decode("ascii").strip()
        require(url.startswith("http://127.0.0.1:"), f"{side} startup output: {url!r}")
        self.processes[side] = process
        self.urls[side] = self.relays[side].server.target = url

    def links(self, enabled):
        for relay in self.relays.values():
            relay.server.blocked = not enabled

    def call(self, service, path, body=None, *, expected=200, relay=False):
        url = self.relays[service].url if relay else self.urls[service]
        data = None if body is None else json.dumps(body).encode("utf-8")
        status, _, raw = exchange(url, "GET" if data is None else "POST", path, data,
                                  {"Content-Type": "application/json"})
        payload = json.loads(raw)
        options = expected if isinstance(expected, tuple) else (expected,)
        require(status in options, (service, path, body, options, status, payload))
        return status, payload

    def lose_reply(self, side, path, body):
        relay = self.relays[side].server
        relay.dropped = None
        relay.drop_path = path
        try:
            self.call(side, path, body, relay=True)
        except RemoteDisconnected:
            require(relay.dropped is not None, "no successful upstream reply to drop")
            return json.loads(relay.dropped)
        finally:
            relay.drop_path = None
        raise AssertionError(f"{side} {path} reply was delivered")


@contextmanager
def lab(root=None):
    with ExitStack() as cleanup:
        if root is None:
            root = Path(cleanup.enter_context(TemporaryDirectory(prefix="station-soundcheck-")))
        root.mkdir(parents=True, exist_ok=True)
        yield Lab(root, cleanup)


@contextmanager
def direct_room(root=None):
    """Two station subprocesses wired directly to each other, without relays."""
    import socket

    with ExitStack() as cleanup:
        if root is None:
            root = Path(cleanup.enter_context(TemporaryDirectory(prefix="station-room-")))
        root.mkdir(parents=True, exist_ok=True)
        program = RunningService(serve_program(root / "program.sqlite"))
        cleanup.callback(program.stop)
        holders = []
        ports = {}
        for side in SIDES:
            sock = socket.socket()
            sock.bind(("127.0.0.1", 0))
            holders.append(sock)
            ports[side] = sock.getsockname()[1]
        for sock in holders:
            sock.close()
        urls = {}
        for side in SIDES:
            peer = SIDES[1 - SIDES.index(side)]
            env = dict(os.environ,
                       STATION_SOUNDCHECK_PEER_URL=f"http://127.0.0.1:{ports[peer]}")
            argv = [sys.executable, "-B", "-m", "station", side, "--database",
                    str(root / f"{side}.sqlite"), "--program-url", program.url,
                    "--port", str(ports[side])]
            process = subprocess.Popen(argv, stdout=subprocess.PIPE, env=env)
            cleanup.callback(stop_process, process)
            require(select.select([process.stdout], [], [], 8)[0], f"{side} startup timed out")
            url = process.stdout.readline().decode("ascii").strip()
            require(url.startswith("http://127.0.0.1:"), f"{side} startup output: {url!r}")
            urls[side] = url
        yield urls


def permit(station, side, name, target, expected=200):
    return station.call(side, PERMITS, dict(request_id=name, target=target), expected=expected)


def apply(station, side, name, target, *, expected=200):
    return station.call(side, APPLY, dict(request_id=name, target=target), expected=expected)[1]


def reconcile(station, side, name):
    return station.call(side, RECONCILE, dict(request_id=name))[1]


def state(station, side):
    return station.call(side, "/soundcheck")[1]


def levels(station):
    return [state(station, side)["actual"] for side in SIDES]


def set_level(station, side, name, target):
    permit(station, side, name, target)
    receipt = apply(station, side, name, target)
    require(reconcile(station, side, name) == receipt, receipt)
    return receipt


def prepare(station):
    require(levels(station) == [0, 0], "initial soundcheck values")
    set_level(station, "air", "air-start", 70)
    set_level(station, "monitor", "monitor-start", -50)
    require(levels(station) == [70, -50], "reference soundcheck values")


def race(station):
    prepare(station)
    targets = {"air": 95, "monitor": 15}
    barrier = Barrier(2)

    def attempt(side):
        barrier.wait(timeout=5)
        return permit(station, side, side + "-race", targets[side], (200, 202))[0]

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = dict(zip(SIDES, pool.map(attempt, SIDES), strict=True))
    require(sorted(first.values()) == [200, 202], first)
    winner, loser = sorted(SIDES, key=first.get)
    require(levels(station) == [70, -50], "permit must not move either fader")
    receipt = apply(station, winner, winner + "-race", targets[winner])
    require(abs(sum(levels(station))) <= 100, receipt)
    require(reconcile(station, winner, winner + "-race") == receipt, receipt)
    rejected, _ = permit(station, loser, loser + "-race", targets[loser], 409)
    return dict(first=first, receipt=receipt, later_status=rejected, levels=levels(station))


def lost(station):
    prepare(station)
    permit(station, "monitor", "m-zero", 0)
    permit(station, "air", "a-negative", -70, 202)
    station.stop("air")
    actual_receipt = station.lose_reply("monitor", APPLY, dict(request_id="m-zero", target=0))
    station.reopen("monitor")
    receipt = apply(station, "monitor", "m-zero", 0)
    require(receipt == actual_receipt and receipt["previous"] == -50 and receipt["actual"] == 0,
            receipt)
    require(receipt["receipt_id"] and receipt["request_id"] == "m-zero", receipt)
    station.reopen("air")
    before = state(station, "monitor")
    queried = station.call("monitor", PERMITS + "/m-zero")[1]
    require(queried["receipt"] == receipt and state(station, "monitor") == before, queried)
    waiting, _ = permit(station, "air", "a-negative", -70, 202)
    require(state(station, "monitor")["confirmed"] == -50, "no confirmation before reconciliation")
    require(reconcile(station, "monitor", "m-zero") == receipt, receipt)
    granted, _ = permit(station, "air", "a-negative", -70)
    negative = apply(station, "air", "a-negative", -70)
    require(reconcile(station, "air", "a-negative") == negative, negative)
    require(levels(station) == [-70, 0], negative)
    set_level(station, "monitor", "m-thirty", 30)
    require(apply(station, "monitor", "m-zero", 0) == receipt, receipt)
    require(levels(station) == [-70, 30], "replay moved a fader")
    apply(station, "monitor", "m-zero", 1, expected=409)
    permit(station, "monitor", "m-zero", 1, 409)
    permit(station, "air", "bad", True, 400)
    station.call("air", PERMITS + "/unknown", expected=404)
    return dict(waiting=waiting, granted=granted, recovered=receipt, final=levels(station))


def safe_pair(station, order):
    prepare(station)
    choices = {"air": 95, "monitor": 0}
    lost_grant = None
    if order[0] == "air":
        lost_grant = station.lose_reply("air", PERMITS, dict(request_id="air-next", target=95))
        station.reopen("air")
        permit(station, "monitor", "monitor-conflict", 15, 202)
    else:
        permit(station, "air", "air-next", 95)
    permit(station, "monitor", "monitor-next", 0)
    if lost_grant is not None:
        _, replayed = permit(station, "air", "air-next", 95)
        require(replayed == lost_grant, replayed)
    station.links(False)
    sums = [sum(levels(station))]
    try:
        for side in order:
            receipt = apply(station, side, side + "-next", choices[side])
            require(receipt["actual"] == choices[side], receipt)
            sums.append(sum(levels(station)))
    finally:
        station.links(True)
    expected_middle = 45 if order[0] == "air" else 70
    require(sums == [20, expected_middle, 95] and levels(station) == [95, 0], sums)
    return dict(order=order, sums=sums, recovered_grant=lost_grant)


def exercise():
    with lab() as station:
        print(json.dumps({"concurrent_permits": race(station)}, ensure_ascii=False))
    with lab() as station:
        print(json.dumps({"lost_apply_reply": lost(station)}, ensure_ascii=False))
    for order in (SIDES, SIDES[::-1]):
        with lab() as station:
            print(json.dumps({"offline_pair": safe_pair(station, order)}, ensure_ascii=False))


def smoke():
    with lab() as station:
        station.call("program", "/tracks", {"track": "G"})
        station.call("program", "/source-blocks", dict(source_id="line", track="G", first_beat=1,
                                                       samples=[44]))
        station.call("program", "/arrangements", dict(arrangement_id="check", revision_id="rev",
                                                       first_beat=1, last_beat=1, tracks=["G"], mutes=[]))
        station.call("program", "/releases", dict(request_id="edition", revision_id="rev"))
        station.call("air", "/air-loads", dict(run_id="run", release_id="edition"))
        body = dict(run_id="run", beat=1, request_id="ordinary")
        original = station.lose_reply("air", "/air-plays", body)
        station.reopen("air")
        receipt = station.call("air", "/air-plays", body)[1]
        ledger = station.call("air", "/air-runs/run/receipts")[1]
        require(receipt == original and receipt["sample"] == 44, receipt)
        require(ledger["receipts"] == [receipt], ledger)
        print(json.dumps({"ordinary_recovered": receipt, "ordinary_receipts": ledger["receipts"]}))


class Readiness(JsonHandler):
    def dispatch(self, method, parts, body):
        if method == "GET" and parts == ("healthz",):
            return {"ready": True, **self.server.configuration.urls}
        raise Problem(404, "unknown_endpoint")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("serve", "smoke", "exercise", "verify"))
    parser.add_argument("--host", choices=("127.0.0.1",), default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--database-dir", type=Path, default=Path(".station/soundcheck"))
    args = parser.parse_args()
    if args.mode == "smoke":
        smoke()
    elif args.mode == "exercise":
        exercise()
    elif args.mode == "verify":
        subprocess.run([sys.executable, "-B", "check_project.py"], check=True)
        exercise()
    else:
        def terminate(*_):
            raise SystemExit(0)

        signal.signal(signal.SIGTERM, terminate)
        with lab(args.database_dir) as station:
            with StationServer(args.port, Readiness, station.db("air"), station) as server:
                print(server.url, flush=True)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass


if __name__ == "__main__":
    main()
