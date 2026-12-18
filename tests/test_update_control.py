import os
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from maplebot.update_control import (Control, UpdateError, GitRelease, initial_state,
                                     rollback_target, read_config, copy_db)
A="a"*40
B="b"*40
class ControlTests(unittest.TestCase):
    def test_owner_only_and_duplicate_request(self):
        with tempfile.TemporaryDirectory() as d:
            c=Control(Path(d))
            c.save(initial_state(A))
            with self.assertRaises(UpdateError): c.queue("update",7,8,now=100)
            self.assertFalse(c.request.exists())
            c.queue("update",8,8,now=100)
            with self.assertRaises(UpdateError): c.queue("update",8,8,now=101)
            self.assertEqual(c.claim()["user"],8)
            with self.assertRaises(UpdateError): c.queue("update",8,8,now=102)
    def test_rollback_deadline_survives_restart(self):
        with tempfile.TemporaryDirectory() as d:
            c=Control(Path(d)); state=initial_state(B)
            state.update(previous=A,rollback_until=86500)
            c.save(state)
            c=Control(Path(d))
            self.assertEqual(rollback_target(c.load(),86499.99),A)
            with self.assertRaises(UpdateError): c.queue("rollback",8,8,now=86500)
    def test_config_does_not_execute_shell_and_keeps_db_absolute(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); (root/".env").write_text('DISCORD_TOKEN="local-test"\nNEXON_API_KEY=example\nMAPLEBOT_DB=data/test.db\n')
            env=read_config(root,{"DISCORD_TOKEN":"external-test"})
            self.assertEqual(env["DISCORD_TOKEN"],"external-test")
            self.assertEqual(env["NEXON_API_KEY"],"example")
            self.assertEqual(env["MAPLEBOT_DB"],str(root/"data/test.db"))
    def test_sqlite_snapshot_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            source,backup=(Path(d)/x for x in ("source.db","backup.db"))
            with sqlite3.connect(source) as db:
                db.execute("create table t (value text)"); db.execute("insert into t values ('first')")
            copy_db(source,backup)
            with sqlite3.connect(source) as db: db.execute("update t set value='changed'")
            copy_db(backup,source)
            with sqlite3.connect(source) as db: self.assertEqual(db.execute("select value from t").fetchone(),("first",))

def git(root,*args):
    return subprocess.check_output(["git","-C",str(root),*args],stderr=subprocess.DEVNULL,text=True).strip()

class GitTests(unittest.TestCase):
    def test_release_from_commit_excludes_local_credentials(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"repo"; root.mkdir()
            git(root,"init","-b","main"); git(root,"config","user.email","test@example.com"); git(root,"config","user.name","Test")
            (root/"VERSION").write_text("1.2.0\n"); (root/"code.py").write_text("print('old')\n")
            git(root,"add","."); git(root,"commit","-m","first")
            repo=GitRelease(root,remote=str(root)); rev=repo.head()
            (root/".env").write_text("DISCORD_TOKEN=local-secret")
            self.assertEqual(repo.fresh_head(),rev)
            self.assertEqual(repo.latest(),rev)
            self.assertEqual(repo.version(rev),"1.2.0")
            target=Path(d)/"export"; repo.export(rev,target)
            self.assertEqual((target/"code.py").read_text(),"print('old')\n")
            self.assertFalse((target/".env").exists())
            (root/"code.py").write_text("local edit")
            with self.assertRaises(UpdateError): repo.fresh_head()

class RequestRaceTests(unittest.TestCase):
    def test_queue_cannot_slip_between_claim_state_and_request_unlink(self):
        import threading
        with tempfile.TemporaryDirectory() as d:
            c=Control(Path(d)); c.save(initial_state(A)); c.queue("update",8,8)
            claimant=Control(Path(d))
            entered=threading.Event(); proceed=threading.Event(); claimed=threading.Event()
            original=c.load
            def paused_load():
                state=original(); entered.set(); proceed.wait(2); return state
            c.load=paused_load
            rejected=[]
            def enqueue():
                try: c.queue("update",8,8)
                except UpdateError: rejected.append(True)
            def claim():
                claimant.claim(); claimed.set()
            t=threading.Thread(target=enqueue); t.start()
            self.assertTrue(entered.wait(2))
            s=threading.Thread(target=claim); s.start()
            claimed.wait(0.2)
            proceed.set()
            t.join(2); s.join(2)
            self.assertEqual(rejected,[True])
            self.assertFalse(c.request.exists())
