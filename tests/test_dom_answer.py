"""Run the extension DOM regression suites when Node.js is available."""
from pathlib import Path
import shutil
import subprocess

import pytest


def test_zero_size_answer_and_hidden_content():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is not on PATH")
    script = Path(__file__).with_suffix(".cjs")
    subprocess.run([node, str(script)], check=True, timeout=25)


def test_dom_streaming_upload_and_sliding_timeout():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is not on PATH")
    script = Path(__file__).with_name("test_dom_streaming.cjs")
    subprocess.run([node, str(script)], check=True, timeout=20)


def test_dom_submit_ack_state_machine():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is not on PATH")
    script = Path(__file__).with_name("test_dom_submit_ack.cjs")
    subprocess.run([node, str(script)], check=True, timeout=20)


def test_dom_task_stop_confirm_dialog():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is not on PATH")
    script = Path(__file__).with_name("test_dom_stop_dialog.cjs")
    subprocess.run([node, str(script)], check=True, timeout=20)
