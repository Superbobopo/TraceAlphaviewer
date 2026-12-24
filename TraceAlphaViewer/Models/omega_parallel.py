"""Lecture des traces Oméga répartie entre le worker du rapport et quelques auxiliaires."""
from pathlib import Path
import pickle
import shutil
import time
import uuid

from Models.diagnostic_parallel import _claim_trace_part
from Models.omega_analysis import read_companion
from Models.resource_policy import FILE_OVERLAP_MIN_BYTES, launch_capacity, worker_estimate


def _result_path(directory, index):
    return Path(directory) / f'omega-{index}.pkl'


def read_claimed(items, directory):
    """Auxiliaire : lit les fichiers encore libres, du dernier au premier."""
    directory = Path(directory)
    for index, path, name in reversed(items):
        if _claim_trace_part(directory, f'omega-{index}'):
            result = read_companion(Path(path), name)
            destination = _result_path(directory, index)
            temporary = destination.with_suffix('.tmp')
            with temporary.open('wb') as output:
                pickle.dump(result, output, protocol=pickle.HIGHEST_PROTOCOL)
            temporary.replace(destination)


class OmegaReading:
    """Chaque fichier est réservé par un seul lecteur ; un auxiliaire défaillant est remplacé sur place."""

    def __init__(self, session, policy):
        self.session, self.policy = session, policy or {}
        self.items, self.tasks = [], []
        self.directory = None

    def __enter__(self):
        return self

    def start(self, companions):
        self.items = [(index, str(path), name) for index, (path, name) in enumerate(companions)]
        sizes = []
        for _, path, _ in self.items:
            try:
                sizes.append(Path(path).stat().st_size)
            except OSError:
                sizes.append(0)
        if not self.session or len(sizes) < 2 or sum(sizes) < FILE_OVERLAP_MIN_BYTES:
            return
        policy = dict(self.policy, worker_bytes=max(self.policy.get('worker_bytes', 0), worker_estimate(max(sizes))))
        capacity = min(launch_capacity(policy, additional=True), len(sizes) - 1)
        if self.policy.get('max_workers', 1) < 2 or capacity < 1:
            return
        from Models.loading_client import WorkerTask
        from Models.worker_process_tree import own_process_tree
        # La fermeture du rapport arrête aussi ses auxiliaires.
        own_process_tree()
        self.directory = Path(self.session) / ('omega-workers-' + uuid.uuid4().hex)
        self.directory.mkdir(parents=True)
        for number in range(capacity):
            self.tasks.append(WorkerTask(self.directory / f'job-{number}', dict(
                mode='omega_reading', items=self.items, session=str(self.directory))))

    def results(self):
        """Résultats dans l'ordre des fichiers, quel que soit leur lecteur."""
        if not self.tasks:
            for _, path, name in self.items:
                yield read_companion(Path(path), name)
            return
        local = {index: read_companion(Path(path), name) for index, path, name in self.items
                 if _claim_trace_part(self.directory, f'omega-{index}')}
        for index, path, name in self.items:
            yield local.pop(index) if index in local else self._collect(index, Path(path), name)

    def _collect(self, index, path, name):
        source = _result_path(self.directory, index)
        while not source.exists() and not all(task.finished.is_set() for task in self.tasks):
            time.sleep(.005)
        try:
            with source.open('rb') as stored:
                result = pickle.load(stored)
            source.unlink()
            return result
        except (OSError, EOFError, pickle.UnpicklingError):
            return read_companion(path, name)

    def __exit__(self, *_):
        for task in self.tasks:
            if not task.finished.is_set():
                task.cancel()
        for task in self.tasks:
            if not task.finished.wait(10):
                raise OSError('Le lecteur Oméga auxiliaire ne se ferme pas')
        if self.directory:
            shutil.rmtree(self.directory, ignore_errors=True)
