"""Exercise bounded runner output without Docker (not an isolation test)."""
import importlib.util
from pathlib import Path

from fastapi.testclient import TestClient


def test_runner_bounds_and_drains_output(tmp_path, monkeypatch):
    path = Path(__file__).resolve().parents[2] / 'sandbox' / 'runner.py'
    spec = importlib.util.spec_from_file_location('katsu_runner_test', path)
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    monkeypatch.setattr(runner, 'WORKSPACE', tmp_path)
    monkeypatch.setattr(runner, 'TOKEN', 'test-token')
    monkeypatch.setattr(runner, 'MAX_OUTPUT_BYTES', 1024)
    headers = {'X-Sandbox-Token': 'test-token'}
    with TestClient(runner.app) as client:
        r = client.post('/jobs/demo/exec', headers=headers, json={
            'cmd': 'python -c "import sys; sys.stdout.write(\'x\'*1000000); sys.stderr.write(\'y\'*1000000)"',
            'timeout': 10,
        })
        assert r.status_code == 200
        data = r.json()
        assert data['exit_code'] == 0 and not data['timed_out']
        assert data['truncated'] and len(data['stdout']) == len(data['stderr']) == 1024
        r = client.post('/jobs/demo/exec', headers=headers, json={'cmd': 'sleep 10', 'timeout': 1})
        assert r.status_code == 200 and r.json()['timed_out']
