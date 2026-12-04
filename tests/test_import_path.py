"""測試用的是這一份 checkout 的程式（pyproject.toml 的 pytest pythonpath）：在 git worktree 裡跑 pytest，
不能測到 editable install 指著的主 checkout。"""

import os

import pytest

pytestmark = pytest.mark.usefixtures("no_sockets")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _inside(path: str, folder: str) -> bool:
    path, folder = os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.abspath(folder))
    return path.startswith(folder + os.sep)


def test_synox_is_imported_from_this_checkout():
    import synox
    assert _inside(synox.__file__, os.path.join(ROOT, "src"))


def test_vendored_sdk_is_imported_from_this_checkout():
    import isdtelekit
    assert _inside(isdtelekit.__file__, os.path.join(ROOT, "vendor"))
