# SPDX-License-Identifier: BSD-3-Clause
# SPDX-FileCopyrightText: 2017 Virgil Dupras
# SPDX-FileCopyrightText: 2017-2026 Andrew Senetar and Send2Trash contributors

# This is a reimplementation of plat_other.py with reference to the
# freedesktop.org trash specification:
#   [1] http://www.freedesktop.org/wiki/Specifications/trash-spec
#   [2] http://www.ramendik.ru/docs/trashspec.html
# See also:
#   [3] http://standards.freedesktop.org/basedir-spec/basedir-spec-latest.html
#
# For external volumes this implementation will raise an exception if it can't
# find or create the user's trash directory.


import errno
import os
import os.path as op
import shutil
import stat
from contextlib import suppress
from datetime import datetime
from urllib.parse import quote

from send2trash.exceptions import TrashPermissionError
from send2trash.util import preprocess_paths

FILES_DIR = b"files"
INFO_DIR = b"info"
INFO_SUFFIX = b".trashinfo"

# Default of ~/.local/share [3]. An empty XDG_DATA_HOME counts as unset,
# and a relative one is invalid and ignored [3], so neither can put the
# trash directory relative to the current working directory.
_xdg_data_home = op.expanduser(os.environb.get(b"XDG_DATA_HOME", b""))
XDG_DATA_HOME = _xdg_data_home if op.isabs(_xdg_data_home) else op.expanduser(b"~/.local/share")
HOMETRASH_B = op.join(XDG_DATA_HOME, b"Trash")
HOMETRASH = os.fsdecode(HOMETRASH_B)

uid = os.getuid()
TOPDIR_TRASH = b".Trash"
TOPDIR_FALLBACK = b".Trash-" + str(uid).encode("ascii")


def is_parent(parent, path):
    path = op.realpath(path)  # In case it's a symlink
    if isinstance(path, str):
        path = os.fsencode(path)
    parent = op.realpath(parent)
    if isinstance(parent, str):
        parent = os.fsencode(parent)
    # Ensure parent ends with a separator to prevent invalid substring matches
    if not parent.endswith(b"/"):
        parent += b"/"
    return path.startswith(parent)


def format_date(date):
    return date.strftime("%Y-%m-%dT%H:%M:%S")


def info_for(src, topdir):
    # ...it MUST not include a ".." directory, and for files not "under" that
    # directory, absolute pathnames must be used. [2]
    if topdir is None:
        src = op.abspath(src)
    else:
        # Resolve parent directories without following the entry being trashed.
        canonical_src = op.abspath(op.join(op.realpath(op.dirname(src)), op.basename(src)))
        canonical_topdir = op.realpath(topdir)
        if op.commonpath((canonical_src, canonical_topdir)) == canonical_topdir:
            src = op.relpath(canonical_src, canonical_topdir)
        else:
            src = op.abspath(src)

    info = "[Trash Info]\n"
    info += "Path=" + quote(src) + "\n"
    info += "DeletionDate=" + format_date(datetime.now()) + "\n"
    return info


def check_create(folder):
    # use 0700 for paths [3]
    if not op.exists(folder):
        os.makedirs(folder, 0o700)


def trash_move(src, dst, topdir=None, cross_dev=False):
    file_name = op.basename(src)
    files_path = op.join(dst, FILES_DIR)
    info_path = op.join(dst, INFO_DIR)
    base_name, ext = op.splitext(file_name)

    counter = 0
    dest_name = file_name
    while op.lexists(op.join(files_path, dest_name)) or op.lexists(op.join(info_path, dest_name + INFO_SUFFIX)):
        counter += 1
        dest_name = base_name + b" " + str(counter).encode("ascii") + ext

    check_create(files_path)
    check_create(info_path)

    info_file = op.join(info_path, dest_name + INFO_SUFFIX)
    with open(info_file, "w") as f:
        f.write(info_for(src, topdir))
    dest_path = op.join(files_path, dest_name)
    if cross_dev:
        shutil.move(os.fsdecode(src), os.fsdecode(dest_path))
    else:
        try:
            os.rename(src, dest_path)
        except OSError:
            with suppress(OSError):
                os.unlink(info_file)
            raise


def find_mount_point(path):
    # Even if something's wrong, "/" is a mount point, so the loop will exit.
    if op.islink(path):
        path = op.dirname(path)
    # Resolve symlinks in parent directories.
    path = op.realpath(path)  # Required to avoid infinite loop
    while not op.isdir(path) or not op.ismount(path):  # Note ismount() does not always detect mounts
        parent = op.split(path)[0]
        if parent == path:
            break
        path = parent
    return path


def find_ext_volume_global_trash(volume_root):
    # from [2] Trash directories (1) check for a .Trash dir with the right
    # permissions set.
    trash_dir = op.join(volume_root, TOPDIR_TRASH)
    if not op.exists(trash_dir):
        return None

    mode = os.lstat(trash_dir).st_mode
    # vol/.Trash must be a directory, cannot be a symlink, and must have the
    # sticky bit set.
    if not op.isdir(trash_dir) or op.islink(trash_dir) or not mode & stat.S_ISVTX:
        return None

    trash_dir = op.join(trash_dir, str(uid).encode("ascii"))
    try:
        check_create(trash_dir)
    except OSError:
        return None
    return trash_dir


def find_ext_volume_fallback_trash(volume_root):
    # from [2] Trash directories (1) create a .Trash-$uid dir.
    trash_dir = op.join(volume_root, TOPDIR_FALLBACK)
    # Try to make the directory, if we lack permission, raise TrashPermissionError
    try:
        check_create(trash_dir)
    except OSError as e:
        if e.errno == errno.EACCES:
            raise TrashPermissionError(e.filename) from e
        raise
    return trash_dir


def find_ext_volume_trash(volume_root):
    trash_dir = find_ext_volume_global_trash(volume_root)
    if trash_dir is None:
        trash_dir = find_ext_volume_fallback_trash(volume_root)
    return trash_dir


# Pull this out so it's easy to stub (to avoid stubbing lstat itself)
def get_dev(path):
    return os.lstat(path).st_dev


def check_removable(path, path_b):
    # Deleting (renaming) a file requires write and execute permission
    # on its parent directory, not write permission on the file itself,
    # so read-only files in a writable directory can be trashed.
    # Resolve symlinks in the directory part only: a path through a
    # symlink followed by ".." (link/../file) has a different real
    # parent than the lexical one abspath() would give, while the
    # final component may itself be a symlink that must not be
    # resolved.
    parent = op.realpath(op.dirname(path_b) or b".")
    if not os.access(parent, os.W_OK | os.X_OK):
        raise OSError(errno.EACCES, f"Permission denied: {path}")
    # Renaming a directory into a different parent also updates its
    # ".." entry, which requires write permission on the directory
    # itself; check that up front instead of failing mid-operation.
    if op.isdir(path_b) and not op.islink(path_b) and not os.access(path_b, os.W_OK):
        raise OSError(errno.EACCES, f"Permission denied: {path}")


def send2trash(paths):
    paths = preprocess_paths(paths)
    for path in paths:
        if isinstance(path, str):
            path_b = os.fsencode(path)
        elif isinstance(path, bytes):
            path_b = path
        else:
            raise TypeError(f"str, bytes or PathLike expected, not {type(path)}")

        if not op.lexists(path_b):
            raise OSError(errno.ENOENT, f"File not found: {path}")
        # ...should check whether the user has the necessary permissions to delete
        # it, before starting the trashing operation itself. [2]
        check_removable(path, path_b)

        dev_path = (
            op.realpath(path_b)
            if op.isdir(path_b) and not op.islink(path_b)
            else op.realpath(op.dirname(op.abspath(path_b)))
        )
        path_dev = get_dev(dev_path)
        # If XDG_DATA_HOME or HOMETRASH do not yet exist we need to stat the
        # home directory, and these paths will be created further on if needed.
        trash_dev = get_dev(op.realpath(op.expanduser(b"~")))

        # if the file to be trashed is on the same device as HOMETRASH we
        # want to move it there.
        if path_dev == trash_dev:
            topdir = XDG_DATA_HOME
            dest_trash = HOMETRASH_B
        else:
            topdir = find_mount_point(dev_path)
            trash_dev = get_dev(topdir)
            if trash_dev != path_dev:
                raise OSError(f"Couldn't find mount point for {path}")
            dest_trash = find_ext_volume_trash(topdir)
        try:
            trash_move(path_b, dest_trash, topdir)
        except OSError as error:
            # Cross link errors default back to HOMETRASH
            if error.errno == errno.EXDEV:
                trash_move(path_b, HOMETRASH_B, XDG_DATA_HOME, cross_dev=True)
            else:
                raise
