"""Open a directory in the system file explorer of the machine that runs TwiCC.

The caller resolves the directory from the stored session or project.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from enum import StrEnum
from sys import platform

# How long to wait for the launcher to report a failure. Some desktops keep it
# running while the file manager is open: past this it counts as launched.
_LAUNCH_WAIT_SECONDS = 3


_LOCAL_HOSTNAMES = frozenset({"localhost", "127.0.0.1", "::1"})


def _hostname_of(host: str) -> str:
    """The name in a ``Host`` header value, without the port (``[::1]:3500`` -> ``::1``)."""
    host = host.strip().lower()
    if host.startswith("["):
        return host[1:host.find("]")] if "]" in host else ""
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def request_is_from_this_machine(request) -> bool:
    """Whether the browser runs on the machine that runs TwiCC (the file explorer would open under its eyes).

    All of: the TCP peer is loopback and no forwarding header is present (``request_is_local``), no
    ``Tailscale-*`` header (``tailscale serve`` proxies tailnet traffic from 127.0.0.1), and the Host the
    browser used is a loopback name. Any doubt refuses: a header can only push the answer toward "no".
    """
    from twicc.auth.local_access import request_is_local

    if not request_is_local(request):
        return False
    # An explicit browser API request. Cross-origin form submissions cannot
    # carry this header, and the API does not allow CORS.
    if request.META.get("HTTP_X_REQUESTED_WITH") != "XMLHttpRequest":
        return False
    if any(key.startswith(("HTTP_X_FORWARDED_", "HTTP_TAILSCALE_")) for key in request.META):
        return False
    hostname = _hostname_of(request.META.get("HTTP_HOST") or "")
    return hostname in _LOCAL_HOSTNAMES


class OpenDirectoryResult(StrEnum):
    OPENED = "opened"
    NOT_LOCAL = "not_local"            # the request does not come from this machine
    NO_DIRECTORY = "no_directory"      # nothing is known for this session / project
    MISSING = "missing"                # the directory is not on disk (any more)
    NO_OPENER = "no_opener"            # the host has no executable opener
    FAILED = "failed"                  # the launcher could not open it


def session_directory(session, project) -> str | None:
    """The directory the header shows for a session, mirroring ``displayDirectory``.

    The git working directory, else the session's cwd, else (a session without
    either) the project's git root or directory. A projectless session has none.
    """
    from twicc.projectless import is_projectless

    if is_projectless(session.project_id):
        return None
    return session.git_directory or session.cwd or project_directory(project)


def project_directory(project) -> str | None:
    """The directory a session of this project will run in (git root, else directory)."""
    from twicc.projectless import is_projectless

    if project is None or is_projectless(project.id):
        return None
    return project.git_root or project.directory


def open_directory(directory: str | None) -> OpenDirectoryResult:
    """Open the directory in the host file explorer. Blocking: call from a thread."""
    if not directory or not os.path.isabs(directory):
        return OpenDirectoryResult.NO_DIRECTORY
    if not os.path.isdir(directory):
        return OpenDirectoryResult.MISSING
    if platform == "darwin":
        # An absolute executable path keeps macOS on its native launcher.
        # Ask Finder to handle the directory even if it is an application bundle.
        opener = shutil.which("/usr/bin/open")
        arguments = ["-b", "com.apple.finder", directory]
    else:
        opener = shutil.which("xdg-open")
        arguments = [directory]
    if opener is None:
        return OpenDirectoryResult.NO_OPENER
    try:
        process = subprocess.Popen(
            [opener, *arguments],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        return OpenDirectoryResult.FAILED
    try:
        return OpenDirectoryResult.OPENED if process.wait(timeout=_LAUNCH_WAIT_SECONDS) == 0 else OpenDirectoryResult.FAILED
    except subprocess.TimeoutExpired:
        return OpenDirectoryResult.OPENED
