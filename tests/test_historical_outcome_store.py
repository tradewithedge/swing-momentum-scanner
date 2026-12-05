import base64
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from historical_outcome_store import capture, checksum, digest, restore, verify_outcome
from test_historical_outcomes import example
from validation_data import canonical
from validation_store import save_snapshot


def ledger(data):
    raw = canonical(data)
    return dict(base64=base64.b64encode(raw).decode(), sha256=digest(raw))


class StoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.src = Path(temp.name)/"signal.sqlite"
        self.dst = Path(temp.name)/"outcome.sqlite"
        self.s, _, self.data,self.reg = example()
        save_snapshot(self.src,self.s)

    def capture(self, **kwargs):
        bundle = dict(registration=self.reg,artifacts={"TEST":ledger(self.data)})
        return capture(self.src,self.dst,self.s["id"],bundle,**kwargs)

    def test_offline_replay_idempotency_and_asof(self):
        before = self.src.read_bytes()
        ids = self.capture()
        self.assertEqual(len(set(ids)),6)
        self.assertEqual(ids,self.capture())
        self.assertEqual(verify_outcome(self.dst,ids[0]),ids[0])
        with self.assertRaises(KeyError): restore(self.dst,ids[0],"2000-01-01T00:00:00Z")
        self.assertEqual(before,self.src.read_bytes())
        with self.assertRaisesRegex(ValueError,"Separate"): capture(self.src,self.src,self.s["id"],{})

    def test_atomic_correction_forks(self):
        old=self.capture()
        prior=[restore(self.dst,i)[0] for i in old]
        parents={checksum(r["manifest"]["logical"]):r["id"] for r in prior}
        self.data["vintage"]="v2"
        with self.assertRaisesRegex(ValueError,"parent"): self.capture()
        with sqlite3.connect(self.dst) as con:
            self.assertEqual(con.execute("select count(*) from outcomes").fetchone()[0],6)
        def correction(version):
            data=dict(self.data,vintage=version)
            bundle=dict(registration=self.reg,artifacts={"TEST":ledger(data)})
            return capture(self.src,self.dst,self.s["id"],bundle,parents,"source correction")
        with ThreadPoolExecutor(2) as pool:
            a,b=pool.map(correction,("v2a","v2b"))
        self.assertNotEqual(a,b)
        self.assertEqual(prior[0],restore(self.dst,old[0])[0])
        with sqlite3.connect(self.dst) as con:
            self.assertEqual(con.execute("select count(*) from corrections where parent=?",
                                         (old[0],)).fetchone()[0],2)
        self.assertEqual(verify_outcome(self.dst,old[0]),old[0])

    def test_quarantine_and_corruption(self):
        i=self.capture()[0]
        r,_=restore(self.dst,i)
        r["body"]["outcome"]["raw_return"]="0.999999999999"
        with sqlite3.connect(self.dst) as con:
            con.execute("update outcomes set record=? where id=?",(canonical(r),i))
        with self.assertRaisesRegex(ValueError,"integrity"): restore(self.dst,i)
        with self.assertRaisesRegex(ValueError,"quarantined"): self.capture()
        with sqlite3.connect(self.dst) as con:
            self.assertEqual(con.execute("select count(*) from quarantine").fetchone()[0],1)

    def test_missing_coverage_artifact_and_denied_network(self):
        with self.assertRaisesRegex(ValueError,"every snapshot member"):
            capture(self.src,self.dst,self.s["id"],dict(registration=self.reg,artifacts={}))
        bad=ledger(self.data)
        bad["sha256"]="0"*64
        with self.assertRaisesRegex(ValueError,"checksum"):
            capture(self.src,self.dst,self.s["id"],dict(registration=self.reg,artifacts={"TEST":bad}))
        script = """from historical_outcome_store import guarded
def caught():
    import socket
    try: socket.getaddrinfo('localhost',80)
    except RuntimeError: pass
guarded(caught)
"""
        proc=subprocess.run([sys.executable,"-c",script],capture_output=True)
        self.assertNotEqual(proc.returncode,0)
        self.assertIn(b"attempted external access",proc.stderr)

    def test_real_p2g1_entry_point_with_synthetic_archive(self):
        from test_validation_archive import bundle
        from validation_data import replay
        snap=replay(bundle())
        save_snapshot(self.src,snap)
        rows=snap["output"]["signals"]
        bundle_data=dict(registration=self.reg,artifacts={
            r["security_id"]:ledger(dict(self.data,security_id=r["security_id"],plan=None))
            for r in rows})
        ids=capture(self.src,self.dst,snap["id"],bundle_data)
        self.assertEqual(len(ids),len(rows)*6)
        self.assertEqual(verify_outcome(self.dst,ids[0]),ids[0])

    def test_historical_scope_rejected(self):
        self.reg["scope"]="historical"
        with self.assertRaisesRegex(ValueError,"outside Gates"): self.capture()
