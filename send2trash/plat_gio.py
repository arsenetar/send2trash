# SPDX-License-Identifier: BSD-3-Clause
# SPDX-FileCopyrightText: 2017 Virgil Dupras
# SPDX-FileCopyrightText: 2017-2026 Andrew Senetar and Send2Trash contributors

from gi.repository import Gio, GLib

from send2trash.exceptions import TrashPermissionError
from send2trash.util import preprocess_paths


def send2trash(paths):
    paths = preprocess_paths(paths)
    for path in paths:
        try:
            f = Gio.File.new_for_path(path)
            f.trash(cancellable=None)
        except GLib.Error as e:
            if e.code == Gio.IOErrorEnum.NOT_SUPPORTED:
                # GIO can report this when it can't create a trash directory on
                # the same device. It doesn't give us that directory's path, so
                # identify the input that failed.
                raise TrashPermissionError(path) from e
            raise OSError(e.message) from e
