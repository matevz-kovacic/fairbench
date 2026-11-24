"""Concurrent batches preserve case identity and drain children before cleanup."""

from concurrent.futures import CancelledError
from datetime import date
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Barrier, Event, Thread, get_ident
import time
import unittest
from unittest.mock import patch

from measurements import planning
from patients.novelty.classification import classify
from exomiser import measurement
from exomiser.adapters import java
from . import batch, parallel


class ParallelBatchTests(unittest.TestCase):
    def setUp(self):
        rows=[{"patient_id":str(i),"assembly":"hg38","exclusion":"","truth":{"entrez_id":str(i)},
               "diseases":[],"novelty":classify({"diseases":[]},{}),
               "publication":{"date":"2020-02-01","lower":"2020-02-01","upper":"2020-02-01"}} for i in range(4)]
        self.cases={row['patient_id']:row for row in rows}
        self.jobs=planning.build(rows,[{"id":"snapshot","assembly":"hg38","start_inclusive":"2020-01-01"}],date(2020,3,1))['jobs']
        self.inputs={name:name for name in self.cases}
        self.parent=get_ident()

    def run_groups(self, execute, save, jobs=None):
        with (patch.object(batch,'SIZE',1),patch.object(parallel,'WORKERS',2),
              patch.object(batch,'run',side_effect=execute),patch.object(measurement.storage,'save',side_effect=save)):
            measurement._measure_parallel(jobs or self.jobs,self.inputs,self.cases,{}, {},None,None,None,None)

    def test_concurrent_cases_keep_correct_outputs_and_parent_thread_commits(self):
        barrier=Barrier(2,timeout=5)
        recorded={}
        def execute(inputs,normalized,engine,analysis,directory,consume,*,cancel):
            self.assertNotEqual(get_ident(),self.parent)
            barrier.wait()
            identifier=inputs[0]
            consume(0,[{'id':identifier,'identifiers':{'entrez_id':identifier},'score':.9}],{})
        def save(results,record,diagnostics):
            self.assertEqual(get_ident(),self.parent)
            self.assertEqual(diagnostics['expected_gene'],self.cases[record.patient_id]['truth'])
            recorded[record.patient_id]=record.correct_gene_rank
        self.run_groups(execute,save)
        self.assertEqual(recorded,{str(i):1 for i in range(4)})

    def test_native_failure_is_recorded_and_other_worker_drains(self):
        started,drained=Event(),Event()
        recorded=[]
        def execute(inputs,normalized,engine,analysis,directory,consume,*,cancel):
            if inputs[0]=='0':
                self.assertTrue(started.wait(5))
                raise batch.NativeBatchError('native failed')
            started.set()
            try:
                self.assertTrue(cancel.wait(5))
                raise CancelledError()
            finally:
                drained.set()
        with self.assertRaisesRegex(batch.NativeBatchError,'native failed'):
            self.run_groups(execute,lambda _,record,diagnostics:recorded.append(record))
        self.assertEqual([(row.patient_id,row.outcome) for row in recorded],[('0','failed')])
        self.assertTrue(drained.is_set())

    def test_record_failure_or_interrupt_stops_other_worker(self):
        for error in (ValueError('rank integrity'),KeyboardInterrupt()):
            with self.subTest(error=type(error).__name__):
                started,drained=Event(),Event()
                def execute(inputs,normalized,engine,analysis,directory,consume,*,cancel):
                    if inputs[0]=='0':
                        self.assertTrue(started.wait(5))
                        consume(0,[],{})
                        return
                    started.set()
                    try:
                        self.assertTrue(cancel.wait(5))
                        raise CancelledError()
                    finally:
                        drained.set()
                def save(*args):
                    raise error
                with self.assertRaises(type(error)):
                    self.run_groups(execute,save)
                self.assertTrue(drained.is_set())

    def test_missing_callback_is_not_recorded_as_patient_failure(self):
        recorded=[]
        with self.assertRaisesRegex(ValueError,'every requested'):
            self.run_groups(lambda *args,**kwargs:None,lambda *args:recorded.append(args),self.jobs[:1])
        self.assertEqual(recorded,[])


class NativeCancellationTests(unittest.TestCase):
    def test_cancel_stops_actual_child_before_returning(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            stop=Event()
            children=[]
            real_launch=subprocess.Popen
            def launch(*args,**kwargs):
                child=real_launch(*args,**kwargs)
                children.append(child)
                return child
            def cancel():
                deadline=time.monotonic()+5
                while not (root/'ready').exists() and time.monotonic()<deadline:
                    time.sleep(.01)
                stop.set()
            watcher=Thread(target=cancel)
            watcher.start()
            try:
                # Windows venv python.exe is a redirector that spawns another
                # process. Use the interpreter itself so this fixture models
                # the direct Java child that production actually cancels.
                interpreter = getattr(sys, '_base_executable', sys.executable) if sys.platform == 'win32' else sys.executable
                command=[interpreter,'-c',"from pathlib import Path; import time; Path("+repr(str(root/'ready'))+").touch(); time.sleep(30)"]
                with patch.object(java.subprocess,'Popen',side_effect=launch):
                    with self.assertRaises(CancelledError):
                        java.execute(command,{'work':root,'reports':root,'cancel':stop},'native')
                self.assertEqual(len(children),1)
                self.assertIsNotNone(children[0].poll())
            finally:
                watcher.join(timeout=6)

    def test_pre_cancelled_batch_does_not_launch_child(self):
        cancel=Event()
        cancel.set()
        with patch.object(java.subprocess,'Popen') as launch:
            with self.assertRaises(CancelledError):
                java.execute(['java'],{'cancel':cancel},'unused')
        launch.assert_not_called()


if __name__=='__main__':
    unittest.main()
