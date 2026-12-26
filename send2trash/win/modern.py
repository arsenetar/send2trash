# Copyright 2017 Virgil Dupras

# This software is licensed under the "BSD" License as described in the "LICENSE" file,
# which should be included with this package. The terms are also available at
# http://www.hardcoded.net/licenses/bsd_license

import os.path as op
from platform import version

import pythoncom
import pywintypes
import winerror
from win32api import FormatMessage
from win32com.shell import shell, shellcon

from send2trash.exceptions import TrashPermissionError
from send2trash.util import preprocess_paths
from send2trash.win.IFileOperationProgressSink import create_sink

# copy engine errors that have a standard Windows equivalent, which Python maps to the right OSError subclass
COPYENGINE_ERRORS = {
    shellcon.COPYENGINE_E_ACCESS_DENIED_SRC: winerror.ERROR_ACCESS_DENIED,
    shellcon.COPYENGINE_E_ACCESS_DENIED_DEST: winerror.ERROR_ACCESS_DENIED,
    shellcon.COPYENGINE_E_SHARING_VIOLATION_SRC: winerror.ERROR_SHARING_VIOLATION,
    shellcon.COPYENGINE_E_SHARING_VIOLATION_DEST: winerror.ERROR_SHARING_VIOLATION,
}


def send2trash(paths):
    paths = preprocess_paths(paths)
    if not paths:
        return
    # convert data type
    paths = [str(path, "mbcs") if not isinstance(path, str) else path for path in paths]
    # convert to full paths
    paths = [op.abspath(path) if not op.isabs(path) else path for path in paths]
    # remove the leading \\?\ if present
    paths = [path[4:] if path.startswith("\\\\?\\") else path for path in paths]
    # Need to initialize the com before using
    pythoncom.CoInitialize()
    # create instance of file operation object
    fileop = pythoncom.CoCreateInstance(
        shell.CLSID_FileOperation,
        None,
        pythoncom.CLSCTX_ALL,
        shell.IID_IFileOperation,
    )
    # default flags to use
    flags = shellcon.FOF_NOCONFIRMATION | shellcon.FOF_NOERRORUI | shellcon.FOF_SILENT | shellcon.FOFX_EARLYFAILURE
    # determine rest of the flags based on OS version
    # use newer recommended flags if available
    if int(version().split(".", 1)[0]) >= 8:
        flags |= 0x20000000 | 0x00080000  # FOFX_ADDUNDORECORD win 8+  # FOFX_RECYCLEONDELETE win 8+
    else:
        flags |= shellcon.FOF_ALLOWUNDO
    # set the flags
    fileop.SetOperationFlags(flags)
    # actually try to perform the operation, this section may throw a
    # pywintypes.com_error which does not seem to create as nice of an
    # error as OSError so wrapping with try to convert
    pysink, sink = create_sink()
    try:
        for path in paths:
            item = shell.SHCreateItemFromParsingName(path, None, shell.IID_IShellItem)
            fileop.DeleteItem(item, sink)
        result = fileop.PerformOperations()
        aborted = fileop.GetAnyOperationsAborted()
        # if non-zero result or aborted throw an exception
        if result or aborted:
            raise OSError(None, None, paths, result)
    except pywintypes.com_error as error:
        if error.hresult == winerror.E_ABORT:
            # the progress sink stopped Windows from deleting items it would not recycle. Windows decides
            # that for all the items at once, so the item it refused first is not necessarily at fault
            raise TrashPermissionError(paths[0] if len(paths) == 1 else paths) from error
        hresult = error.hresult
        if pysink.errors:
            # name the item that failed rather than the last one queued
            path, hresult = pysink.errors[0]
        code = COPYENGINE_ERRORS.get(hresult & 0xFFFFFFFF)
        if code:
            # trailing period dropped, as Python does for its own Windows errors
            raise OSError(None, FormatMessage(code).rstrip(" .\r\n"), path, code) from error
        # convert to standard OS error, allows other code to get a
        # normal errno
        raise OSError(None, error.strerror, path, error.hresult) from error
    finally:
        # Need to make sure we call this once fore every init
        pythoncom.CoUninitialize()
