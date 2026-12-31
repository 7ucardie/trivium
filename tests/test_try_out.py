"""scripts/try_out.py, with a router that is not real: does it see what works and what does not?"""

import importlib.util
import os
import threading
from pathlib import Path

import pytest

if os.name == "nt":
    pytest.skip("the script needs a Unix terminal", allow_module_level=True)

from trivium import server  # noqa: E402
from test_runtime import CFG, CODE, QUICK, FakeEngine  # noqa: E402

spec = importlib.util.spec_from_file_location("try_out", Path(__file__).parent.parent / "scripts/try_out.py")
try_out = importlib.util.module_from_spec(spec)
spec.loader.exec_module(try_out)


class Engine(FakeEngine):
    def generate(self, prompt, max_tokens=2048):
        yield "409 is Conflict"


@pytest.fixture
def tried(tmp_path):
    httpd = server.make_server(Engine({"409": QUICK, "retry": CODE}), 0, cfg=CFG)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield try_out.Try(tmp_path, httpd.server_port, "mlx")
    httpd.shutdown()


def test_everything_works(tried, capsys):
    tried.routing(), tried.answer(), tried.approval(local=True)
    assert tried.failed == 0, capsys.readouterr().out


def test_failures_are_seen(tried, capsys, monkeypatch):
    monkeypatch.setitem(try_out.PROMPTS, "what does HTTP 409 mean", "claude-opus")
    tried.routing()
    assert tried.failed == 1 and "expected claude-opus" in capsys.readouterr().out
    # When the guard does not ask, Claude Code opens at once: two steps of the third part must notice.
    (tried.folder / "confirm.yaml").write_text((tried.folder / "plain.yaml").read_text())
    tried.approval(local=False)
    out = capsys.readouterr().out
    assert "FAILED it asks" in out and "FAILED Enter sends nothing" in out
