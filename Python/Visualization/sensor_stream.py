# Author: Sawyer
# Last Updated: 12/7/26
# Purpose: Collects and parses data from each sensor 

import asyncio, csv, struct, threading, time
import numpy as np
from bleak import BleakClient, BleakScanner

## This program streams the data from each sensor with bluetooth
# name: (service UUID, characteristic UUID)
SENSORS = {
    "shoulder": ("f06a5de9-5c7e-4b20-aef9-c120fb6711e4", "f2181a7e-86de-4c6f-8d0d-1df47cadcd30"),
    "elbow":    ("da16f14a-c4c6-11f0-8de9-0242ac120002", "da16f370-c4c6-11f0-8de9-0242ac120002"),
    "wrist":    ("f6024b44-c65f-11f0-8de9-0242ac120002", "004dac4c-c660-11f0-8de9-0242ac120002"),
}
PACKET = struct.Struct("<4hI")      # 4 x int16 quaternion + uint32 device millis (12 bytes)
# For testing with fewer sensors: list only the ones that are working.
ENABLED = ["shoulder", "elbow", "wrist"]          # e.g. shoulder is missing
# A disabled sensor copies another sensor's orientation (or None = stays at its start pose)
STAND_IN = {"shoulder": "elbow"}

class SensorHub:
    def __init__(self):
        self.lock = threading.Lock()
        self.latest = {n: None for n in SENSORS}
        self.status = {n: "scanning" for n in SENSORS}
        self.recording = False
        self.log = {n: [] for n in SENSORS}
        self._thread = threading.Thread(target=lambda: asyncio.run(self._main()), daemon=True)
        self.status = {n: ("scanning" if n in ENABLED else "disabled") for n in SENSORS}

    def start(self):
        self._thread.start()

    # ---- called from the GUI thread ----
    def get_latest(self): 
        """(shoulder, elbow, wrist), or None until every ENABLED sensor has reported."""
        with self.lock:
            latest = dict(self.latest)
        if any(latest[n] is None for n in ENABLED):
            return None
        out = []
        for n in SENSORS:
            if n in ENABLED:
                out.append(latest[n])
            else:
                src = STAND_IN.get(n)
                out.append(latest[src] if src in ENABLED else np.array([1.0, 0.0, 0.0, 0.0]))
        return tuple(out)

    def status_text(self):
        return "\n".join(f"{n}: {s}" for n, s in self.status.items())

    def start_recording(self):
        with self.lock:
            self.log = {n: [] for n in SENSORS}
            self.recording = True

    def stop_and_save(self):
        with self.lock:
            self.recording = False
            log = {n: list(v) for n, v in self.log.items()}
        stamp = time.strftime("%Y%m%d-%H%M%S")
        for n, rows in log.items():
            path = f"{n}-live-{stamp}.csv"
            with open(path, "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["wW", "wX", "wY", "wZ", "device_ms", "pc_time"])
                for pc, ms, q in rows:
                    w.writerow([f"{v:.5f}" for v in q] + [ms, f"{pc:.4f}"])
            print(f"INFO: saved {len(rows)} samples -> {path}")

    # ---- BLE thread ----
    def _on_data(self, name, data):
        if len(data) != PACKET.size:        # ignores the initial "waiting" value
            return
        w, x, y, z, ms = PACKET.unpack(bytes(data))
        q = np.array([w, x, y, z], dtype=float) / 16384.0
        n = np.linalg.norm(q)
        if n < 0.5:                         # corrupt packet
            return
        q /= n
        with self.lock:
            self.latest[name] = q
            if self.recording:
                self.log[name].append((time.perf_counter(), ms, q))

    async def _sensor_loop(self, name, delay):
        svc, chr_uuid = SENSORS[name]
        await asyncio.sleep(delay)          # stagger scans so they don't collide
        while True:
            try:
                self.status[name] = "scanning"
                dev = await BleakScanner.find_device_by_filter(
                    lambda d, a: svc in [u.lower() for u in a.service_uuids], timeout=10)
                if dev is None:
                    continue
                async with BleakClient(dev) as client:
                    await client.start_notify(chr_uuid, lambda _, d: self._on_data(name, d))
                    self.status[name] = "connected"
                    print(f"INFO: {name} connected")
                    while client.is_connected:
                        await asyncio.sleep(0.5)
            except Exception as e:
                print(f"WARN: {name}: {e}")
            self.latest[name] = None
            self.status[name] = "reconnecting"
            await asyncio.sleep(1)
        
    async def _main(self):
                    await asyncio.gather(*(self._sensor_loop(n, i * 1.5)
                            for i, n in enumerate(ENABLED)))