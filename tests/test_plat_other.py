import codecs
import errno
import os
import shutil
import stat
import sys
import uuid
from configparser import ConfigParser
from os import path as op
from tempfile import NamedTemporaryFile, mkdtemp

import pytest

from send2trash import TrashPermissionError

if sys.platform == "win32":
    pytest.skip("Skipping non-windows tests", allow_module_level=True)
else:
    import send2trash.plat_other
    from send2trash.plat_other import is_parent
    from send2trash.plat_other import send2trash as s2t

INFO_SUFFIX = send2trash.plat_other.INFO_SUFFIX.decode()
HOMETRASH = send2trash.plat_other.HOMETRASH


@pytest.fixture(name="test_files")
def fixture_test_files():
    files = list(
        map(
            lambda index: NamedTemporaryFile(
                dir=op.expanduser("~"),
                prefix=f"send2trash_test{index}",
                delete=False,
            ),
            range(10),
        )
    )
    for file in files:
        file.close()
    assert all(op.exists(file.name) for file in files) is True
    yield files
    filenames = [op.basename(file.name) for file in files]
    for filename in filenames:
        os.remove(op.join(HOMETRASH, "files", filename))
        os.remove(op.join(HOMETRASH, "info", filename + INFO_SUFFIX))


def test_trash(test_file):
    s2t(test_file)
    assert op.exists(test_file) is False


@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root bypasses file permission checks",
)
def test_trash_readonly_file(tmp_path, monkeypatch):
    # A read-only file in a writable directory can be renamed into the
    # trash: deleting requires write permission on the parent directory,
    # not on the file itself.
    data_home = tmp_path / ".local" / "share"
    trash = data_home / "Trash"
    source = tmp_path / "readonly.txt"
    source.write_text("trash this file")
    source.chmod(0o444)

    backend = send2trash.plat_other
    monkeypatch.setattr(backend, "XDG_DATA_HOME", os.fsencode(data_home))
    monkeypatch.setattr(backend, "HOMETRASH_B", os.fsencode(trash))
    # Keep the file and the trash on the "same device" even when tmp_path
    # is on a different filesystem than the home directory.
    monkeypatch.setattr(backend, "get_dev", lambda path: 1)

    s2t(source)

    assert not source.exists()
    assert (trash / "files" / "readonly.txt").read_text() == "trash this file"
    assert (trash / "info" / "readonly.txt.trashinfo").is_file()


@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root bypasses file permission checks",
)
def test_trash_through_symlink_dotdot(tmp_path, monkeypatch):
    # A path through a symlink followed by ".." (link/../file) lives in
    # a different real parent than the lexical one: the permission
    # check must use the real parent, not deny the trash because the
    # lexical parent is unwritable.
    real = tmp_path / "real"
    deep = real / "deep"
    deep.mkdir(parents=True)
    source = real / "file.txt"
    source.write_text("trash this file")
    lexical = tmp_path / "lexical"
    lexical.mkdir()
    (lexical / "link").symlink_to(deep, target_is_directory=True)

    data_home = tmp_path / "data"
    trash = data_home / "Trash"
    backend = send2trash.plat_other
    monkeypatch.setattr(backend, "XDG_DATA_HOME", os.fsencode(data_home))
    monkeypatch.setattr(backend, "HOMETRASH_B", os.fsencode(trash))
    monkeypatch.setattr(backend, "get_dev", lambda path: 1)

    lexical.chmod(0o500)
    try:
        s2t(str(lexical / "link" / ".." / "file.txt"))
    finally:
        lexical.chmod(0o700)

    assert not source.exists()
    assert (trash / "files" / "file.txt").read_text() == "trash this file"


@pytest.mark.parametrize("symlink_source", [False, True])
def test_trash_with_symlink_home(tmp_path, monkeypatch, symlink_source):
    home = tmp_path / "real_home"
    home.mkdir()
    home_link = tmp_path / "home"
    home_link.symlink_to(home, target_is_directory=True)
    data_home = home_link / ".local" / "share"
    trash = data_home / "Trash"
    source = home_link / "file.txt"
    target = home / "target.txt"
    if symlink_source:
        target.write_text("keep the target")
        source.symlink_to(target)
    else:
        source.write_text("trash this file")

    backend = send2trash.plat_other
    original_expanduser = op.expanduser
    original_get_dev = backend.get_dev

    def expanduser(path):
        return os.fsencode(home_link) if path == b"~" else original_expanduser(path)

    def get_dev(path):
        # Model a home symlink located on a different device from its target.
        if os.fsencode(path) == os.fsencode(home_link):
            return "symlink device"
        return original_get_dev(path)

    def unexpected_external_trash(path):
        pytest.fail("a file on the home device should use the home trash")

    monkeypatch.setattr(op, "expanduser", expanduser)
    monkeypatch.setattr(backend, "get_dev", get_dev)
    monkeypatch.setattr(backend, "XDG_DATA_HOME", os.fsencode(data_home))
    monkeypatch.setattr(backend, "HOMETRASH_B", os.fsencode(trash))
    monkeypatch.setattr(backend, "find_ext_volume_trash", unexpected_external_trash)

    s2t(source)

    assert not source.exists()
    assert (trash / "info" / "file.txt.trashinfo").is_file()
    trashed = trash / "files" / "file.txt"
    if symlink_source:
        assert trashed.is_symlink()
        assert target.read_text() == "keep the target"
    else:
        assert trashed.read_text() == "trash this file"


def test_multitrash(test_files):
    file_names = [file.name for file in test_files]
    s2t(file_names)
    assert any(op.exists(filename) for filename in file_names) is False


@pytest.mark.parametrize("collision", [False, True])
def test_trash_cross_device_retry(tmp_path, monkeypatch, collision):
    source = tmp_path / "test.txt"
    source.write_text("new contents", encoding="utf-8")
    trash = tmp_path / "Trash"
    files = trash / "files"
    info = trash / "info"
    files.mkdir(parents=True)
    info.mkdir()
    if collision:
        (files / source.name).write_text("existing contents", encoding="utf-8")
        (info / (source.name + INFO_SUFFIX)).write_text("existing info", encoding="utf-8")

    monkeypatch.setattr(send2trash.plat_other, "HOMETRASH_B", os.fsencode(trash))
    monkeypatch.setattr(send2trash.plat_other, "XDG_DATA_HOME", os.fsencode(tmp_path))
    monkeypatch.setattr(send2trash.plat_other, "get_dev", lambda path: 1)

    def cross_device_rename(src, dst):
        raise OSError(errno.EXDEV, "Invalid cross-device link")

    monkeypatch.setattr(send2trash.plat_other.os, "rename", cross_device_rename)
    s2t(source)

    dest_name = "test 1.txt" if collision else source.name
    expected_names = {source.name, dest_name}
    assert not source.exists()
    assert {path.name for path in files.iterdir()} == expected_names
    assert {path.name for path in info.iterdir()} == {name + INFO_SUFFIX for name in expected_names}
    assert (files / dest_name).read_text(encoding="utf-8") == "new contents"
    cfg = ConfigParser()
    cfg.read(info / (dest_name + INFO_SUFFIX))
    assert cfg.get("Trash Info", "Path", raw=True) == source.name
    if collision:
        assert (files / source.name).read_text(encoding="utf-8") == "existing contents"
        assert (info / (source.name + INFO_SUFFIX)).read_text(encoding="utf-8") == "existing info"


@pytest.mark.parametrize("error_number", [errno.EXDEV, errno.EACCES])
def test_trash_move_rename_failure(tmp_path, monkeypatch, error_number):
    source = tmp_path / "test.txt"
    source.write_text("contents", encoding="utf-8")
    trash = tmp_path / "Trash"
    error = OSError(error_number, "rename failed")

    def failed_rename(src, dst):
        raise error

    monkeypatch.setattr(send2trash.plat_other.os, "rename", failed_rename)
    with pytest.raises(OSError) as raised:
        send2trash.plat_other.trash_move(os.fsencode(source), os.fsencode(trash))

    assert raised.value is error
    assert source.read_text(encoding="utf-8") == "contents"
    assert list((trash / "files").iterdir()) == []
    assert list((trash / "info").iterdir()) == []


def test_trash_move_cross_device_failure_removes_info(tmp_path, monkeypatch):
    source = tmp_path / "test.txt"
    source.write_text("contents", encoding="utf-8")
    trash = tmp_path / "Trash"
    error = OSError(errno.EACCES, "move failed")

    def failed_move(src, dst):
        raise error

    monkeypatch.setattr(send2trash.plat_other.shutil, "move", failed_move)
    with pytest.raises(OSError) as raised:
        send2trash.plat_other.trash_move(
            os.fsencode(source), os.fsencode(trash), cross_dev=True
        )

    assert raised.value is error
    assert source.read_text(encoding="utf-8") == "contents"
    assert list((trash / "files").iterdir()) == []
    assert list((trash / "info").iterdir()) == []


def test_trash_move_rename_failure_preserves_error_if_cleanup_fails(tmp_path, monkeypatch):
    source = tmp_path / "test.txt"
    source.write_text("contents", encoding="utf-8")
    trash = tmp_path / "Trash"
    rename_error = OSError(errno.EACCES, "rename failed")
    unlinked = []

    def failed_rename(src, dst):
        raise rename_error

    def failed_unlink(path):
        unlinked.append(path)
        raise OSError(errno.EACCES, "unlink failed")

    monkeypatch.setattr(send2trash.plat_other.os, "rename", failed_rename)
    monkeypatch.setattr(send2trash.plat_other.os, "unlink", failed_unlink)
    with pytest.raises(OSError) as raised:
        send2trash.plat_other.trash_move(os.fsencode(source), os.fsencode(trash))

    assert raised.value is rename_error
    assert unlinked == [os.fsencode(trash / "info" / (source.name + INFO_SUFFIX))]


def touch(path):
    with open(path, "a", encoding="utf-8"):
        os.utime(path, None)


def _filesys_enc():
    enc = sys.getfilesystemencoding()
    # Get canonical name of codec
    return codecs.lookup(enc).name


@pytest.fixture(name="gen_unicode_file")
def fixture_gen_unicode_file():
    name = "send2trash_tést1"
    file = op.join(op.expanduser(b"~"), name.encode("utf-8"))
    touch(file)
    assert op.exists(file) is True
    yield file
    # Cleanup trash files on supported platforms
    if sys.platform != "win32" and op.exists(op.join(HOMETRASH, "files", name)):
        os.remove(op.join(HOMETRASH, "files", name))
        os.remove(op.join(HOMETRASH, "info", name + INFO_SUFFIX))
    if op.exists(file):
        os.remove(file)


@pytest.mark.skipif(_filesys_enc() == "ascii", reason="Requires Unicode filesystem")
def test_trash_bytes(gen_unicode_file):
    s2t(gen_unicode_file)
    assert not op.exists(gen_unicode_file)


@pytest.mark.skipif(_filesys_enc() == "ascii", reason="Requires Unicode filesystem")
def test_trash_unicode(gen_unicode_file):
    s2t(gen_unicode_file.decode(sys.getfilesystemencoding()))
    assert not op.exists(gen_unicode_file)


class ExtVol:
    def __init__(self, path):
        self.trash_topdir = path
        self.trash_topdir_b = os.fsencode(self.trash_topdir)

        def s_getdev(path):
            st = os.lstat(path)
            path_real = op.realpath(path)
            if isinstance(path_real, bytes):
                topdir_real = os.fsencode(op.realpath(self.trash_topdir))
            else:
                topdir_real = op.realpath(self.trash_topdir)
            if path_real == topdir_real or is_parent(self.trash_topdir, path):
                return "dev"
            return st.st_dev

        def s_ismount(path):
            if op.realpath(path) in (
                op.realpath(self.trash_topdir),
                op.realpath(self.trash_topdir_b),
            ):
                return True
            return old_ismount(path)

        self.old_ismount = old_ismount = op.ismount
        self.old_getdev = send2trash.plat_other.get_dev
        send2trash.plat_other.os.path.ismount = s_ismount
        send2trash.plat_other.get_dev = s_getdev

    def cleanup(self):
        send2trash.plat_other.get_dev = self.old_getdev
        send2trash.plat_other.os.path.ismount = self.old_ismount
        shutil.rmtree(self.trash_topdir)


@pytest.fixture(name="gen_ext_vol")
def fixture_gen_ext_vol():
    trash_topdir = mkdtemp(prefix="s2t")
    volume = ExtVol(trash_topdir)
    file_name = "test.txt"
    file_path = op.join(volume.trash_topdir, file_name)
    touch(file_path)
    assert op.exists(file_path) is True
    yield volume, file_name, file_path
    volume.cleanup()


def test_trash_topdir(gen_ext_vol):
    trash_dir = op.join(gen_ext_vol[0].trash_topdir, ".Trash")
    os.mkdir(trash_dir, 0o777 | stat.S_ISVTX)

    s2t(gen_ext_vol[2])
    assert op.exists(gen_ext_vol[2]) is False

    if sys.platform == "darwin":
        # On macOS, we can only verify the file was removed from original location
        pass
    else:
        # Others platforms we can test
        assert op.exists(op.join(trash_dir, str(os.getuid()), "files", gen_ext_vol[1])) is True
        assert (
            op.exists(
                op.join(
                    trash_dir,
                    str(os.getuid()),
                    "info",
                    gen_ext_vol[1] + INFO_SUFFIX,
                )
            )
            is True
        )

        cfg = ConfigParser()
        cfg.read(op.join(trash_dir, str(os.getuid()), "info", gen_ext_vol[1] + INFO_SUFFIX))
        assert (gen_ext_vol[1] == cfg.get("Trash Info", "Path", raw=True)) is True


def test_trash_topdir_fallback(gen_ext_vol):
    s2t(gen_ext_vol[2])
    assert op.exists(gen_ext_vol[2]) is False
    assert (
        op.exists(
            op.join(
                gen_ext_vol[0].trash_topdir,
                ".Trash-" + str(os.getuid()),
                "files",
                gen_ext_vol[1],
            )
        )
        is True
    )


def test_trash_topdir_failure(gen_ext_vol):
    # A file directly in the read-only topdir cannot be removed at all:
    # its parent directory is not writable, so this is a regular
    # PermissionError, not TrashPermissionError (which is for trash
    # directory problems).
    os.chmod(gen_ext_vol[0].trash_topdir, 0o500)  # not writable to induce the exception
    try:
        with pytest.raises(PermissionError) as excinfo:
            s2t([gen_ext_vol[2]])
        assert not isinstance(excinfo.value, TrashPermissionError)
    finally:
        os.chmod(gen_ext_vol[0].trash_topdir, 0o700)  # writable to allow deletion

    # A file in a writable subdirectory passes the removal check, but
    # creating the ".Trash-$uid" directory in the read-only topdir
    # fails: that is what TrashPermissionError covers.
    subdir = op.join(gen_ext_vol[0].trash_topdir, "subdir")
    os.mkdir(subdir, 0o700)
    file_path = op.join(subdir, gen_ext_vol[1])
    touch(file_path)
    os.chmod(gen_ext_vol[0].trash_topdir, 0o500)
    try:
        pytest.raises(TrashPermissionError, s2t, [file_path])
    finally:
        os.chmod(gen_ext_vol[0].trash_topdir, 0o700)  # writable to allow deletion


def test_trash_symlink(gen_ext_vol):
    # Generating a random uuid named path for symlink
    sl_dir = op.join(op.expanduser("~"), "s2t_" + str(uuid.uuid4()))
    os.mkdir(op.join(gen_ext_vol[0].trash_topdir, "subdir"), 0o700)
    file_path = op.join(gen_ext_vol[0].trash_topdir, "subdir", gen_ext_vol[1])
    touch(file_path)
    os.symlink(op.join(gen_ext_vol[0].trash_topdir, "subdir"), sl_dir)
    s2t(op.join(sl_dir, gen_ext_vol[1]))
    assert op.exists(file_path) is False
    assert (
        op.exists(
            op.join(
                gen_ext_vol[0].trash_topdir,
                ".Trash-" + str(os.getuid()),
                "files",
                gen_ext_vol[1],
            )
        )
        is True
    )
    os.remove(sl_dir)


def test_is_parent_substring_path_bug_e2e():
    """
    End-to-end test that is_parent() substring bug doesn't affect trashing.

    This test prevents a bug where paths like ~/.local/share (HOMETRASH) would be
    incorrectly considered as the parent of ~/.local/shared due to simple substring
    matching without checking for path separators. This would cause incorrect relative
    path computation in the trash info file (should be absolute path since the file
    is not actually under ~/.local/share).
    """
    # Create a sibling directory to HOMETRASH with a similar name
    shared_dir = op.expanduser("~/.local/shared")
    os.makedirs(shared_dir, exist_ok=True)

    try:
        # Create a test file in the shared directory
        test_file = op.join(shared_dir, "test_substring_bug.txt")
        touch(test_file)
        assert op.exists(test_file) is True

        # Trash the file
        s2t(test_file)

        # File should be removed from original location
        assert op.exists(test_file) is False

        # Find the trash info file for this test file
        trash_info_dir = op.join(HOMETRASH, "info")
        trash_info_files = [f for f in os.listdir(trash_info_dir) if "substring_bug" in f]
        assert len(trash_info_files) > 0, "No trash info file found for test file"

        # Read the trash info file and verify the path is absolute
        info_file_path = op.join(trash_info_dir, trash_info_files[0])
        cfg = ConfigParser()
        cfg.read(info_file_path)
        trashed_path = cfg.get("Trash Info", "Path", raw=True)

        # The path should be absolute, not relative
        # If the bug exists, it might be a relative path like "shared/test_substring_bug.txt"
        # instead of the full absolute path
        assert op.isabs(trashed_path) or trashed_path.startswith("/"), (
            f"Path in trash info should be absolute, got: {trashed_path}. "
            "This suggests is_parent() is incorrectly treating ~/.local/share as parent."
        )

    finally:
        # Cleanup
        if op.exists(shared_dir):
            shutil.rmtree(shared_dir)
        # Clean up any trash files created by this test
        trash_files_dir = op.join(HOMETRASH, "files")
        trash_info_dir = op.join(HOMETRASH, "info")
        if op.exists(trash_files_dir):
            for f in os.listdir(trash_files_dir):
                if "substring_bug" in f:
                    os.remove(op.join(trash_files_dir, f))
        if op.exists(trash_info_dir):
            for f in os.listdir(trash_info_dir):
                if "substring_bug" in f:
                    os.remove(op.join(trash_info_dir, f))
