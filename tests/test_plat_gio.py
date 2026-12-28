# SPDX-License-Identifier: BSD-3-Clause
# SPDX-FileCopyrightText: 2026 Andrew Senetar and Send2Trash contributors

import errno
import os
import runpy
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from send2trash.exceptions import TrashPermissionError

BACKEND = Path(__file__).parents[1] / "send2trash" / "plat_gio.py"


@pytest.mark.parametrize("path", ["second.txt", b"second.txt", Path("second.txt")], ids=["str", "bytes", "pathlike"])
def test_unsupported_trash_reports_failing_path(monkeypatch, path):
    class GioError(Exception):
        code = 15

    cause = GioError("Unable to trash file across filesystem boundaries")
    repository = Mock()
    repository.GLib.Error = GioError
    repository.Gio.IOErrorEnum.NOT_SUPPORTED = GioError.code
    repository.Gio.File.new_for_path.return_value.trash.side_effect = [True, cause]
    monkeypatch.setitem(sys.modules, "gi.repository", repository)

    # Load a private copy so the test works with or without PyGObject installed.
    send2trash = runpy.run_path(str(BACKEND))["send2trash"]

    with pytest.raises(TrashPermissionError) as raised:
        send2trash(["first.txt", path])

    assert raised.value.filename == os.fspath(path)
    assert raised.value.errno == errno.EACCES
    assert raised.value.__cause__ is cause
