"""scripts/update_deps.py: which update may break something, and which is too young."""

import importlib.util
from datetime import datetime, timezone
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("update_deps", Path(__file__).parent.parent / "scripts/update_deps.py")
deps = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deps)


@pytest.mark.parametrize("old, new, breaking", [
    ("2.5.0", "2.8.0", False), ("2.5.0", "3.0", True), ("0.32.5", "0.32.9", False), ("0.32.5", "0.33.0", True),
    ("0.32.5", "1.0", True), ("0.0.6", "0.0.7", True), ("2026.11.25", "2027.1.3", False), ("5.20.2.post1", "5.21", False)])
def test_breaking(old, new, breaking):
    assert deps.is_breaking([old], [new]) is breaking


def test_the_limit_given_to_uv():
    assert [deps.next_line(v) for v in ("2.5.0", "0.32.5", "0.0.6", "2026.9.29")] == ["3", "0.33", "0.0.7", None]


@pytest.mark.parametrize("was, now", [
    ("laya>=0.3.20,<0.4", "laya>=0.3.20"), ("llama-cpp-python==0.3.35", "llama-cpp-python>=0.3.35"), ("torch<3", "torch"),
    ("mlx>=0.32.2; sys_platform == 'darwin'", "mlx>=0.32.2; sys_platform == 'darwin'"),
    ("mlx==0.32.2,<0.33; sys_platform=='darwin' and python_version<'3.15'",
     "mlx>=0.32.2; sys_platform=='darwin' and python_version<'3.15'")])
def test_a_major_update_frees_the_version_but_keeps_the_marker(was, now):
    assert deps.loosen(was) == now


def test_newest_skips_young_yanked_and_test_versions():
    def up(day, yanked=False):
        return [{"upload_time_iso_8601": f"2026-12-{day:02}T08:00:00.000000Z", "yanked": yanked}]
    files = {"1.9": up(1), "1.10": up(2), "1.11": up(3, yanked=True), "2.0rc1": up(4), "2.0": up(27), "1.12": []}
    assert deps.newest(files, datetime(2026, 12, 25, tzinfo=timezone.utc)) == "1.10"


def test_reads_the_lock_and_the_project():
    import tomllib

    root = Path(__file__).parent.parent
    named, lock = deps.direct(tomllib.loads((root / "pyproject.toml").read_text())), deps.locked(root / "uv.lock")
    assert {"mlx", "torch", "laya", "llama-cpp-python", "pytest"} <= set(named) <= set(lock)
    assert deps.MEASURED <= set(named) and "trivium" not in lock
