import json
import subprocess
import sys


def test_cli_persists_state_across_processes(store):
    from jobbot.system import set_pause

    set_pause(store, True)
    for command in (["health"], ["tool", "system_status"]):
        result = subprocess.run(
            [sys.executable, "-m", "jobbot", *command], capture_output=True, check=True
        )
        assert json.loads(result.stdout)["paused"]
