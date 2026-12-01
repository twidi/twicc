"""File tree business logic: directory listing and file search.

Extracted from views.py to keep views as thin HTTP wrappers.
"""

import os
import stat
import subprocess
import time
from collections import deque

import psutil
from django.http import Http404, JsonResponse

from twicc.core.models import Project, Session
from twicc.core.ui_messages import ui_error, ui_message_text
from twicc.git import read_only_git_env
from twicc.roots import allowed_base_dirs

NODE_THRESHOLD = 200  # Max cumulative nodes before stopping expansion
# Max time spent reading directories ahead of the requested one. Checked between
# two directories: a read already started cannot be interrupted.
READ_AHEAD_SECONDS = 1.0

# Filesystems where reading one directory can be very expensive (a Borg mount
# loads a whole archive) or can hang (a remote host). Any ``fuse*`` type counts
# too, except ``fuseblk`` (local NTFS or exFAT disks).
SLOW_FILESYSTEM_TYPES = frozenset({
    "9p", "afpfs", "afs", "ceph", "cifs", "macfuse", "nfs", "nfs4", "osxfuse",
    "smb3", "smbfs", "webdav",
})


def _is_slow_filesystem_type(fstype):
    if fstype == "fuseblk":
        return False
    return fstype.startswith("fuse") or fstype in SLOW_FILESYSTEM_TYPES


def _mounted_filesystems():
    """Return {mount point: filesystem type}. Reads the mount table only."""
    try:
        return {part.mountpoint: part.fstype for part in psutil.disk_partitions(all=True)}
    except OSError:
        return {}


def _is_on_slow_filesystem(real_path, mounts):
    """Tell whether a resolved path lives on a FUSE or network filesystem."""
    current = real_path
    while True:
        if current in mounts:
            return _is_slow_filesystem_type(mounts[current])
        parent = os.path.dirname(current)
        if parent == current:
            return False
        current = parent


def check_directory(dir_path, missing_error=None):
    """Return an error response when ``dir_path`` is not a usable directory.

    ``missing_error`` is the payload for an absent path (default: the
    ``backend.file_tree.directory_missing`` one). Any other failure (dead
    mount, permission) reports its reason. Blocking: a stat on a slow mount can
    take minutes, so never call it on the event loop or the shared thread.
    """
    if missing_error is None:
        missing_error = ui_error('Directory not found', 'backend.file_tree.directory_missing')
    try:
        mode = os.stat(dir_path).st_mode
    except (FileNotFoundError, NotADirectoryError):
        return JsonResponse(missing_error, status=404)
    except OSError as error:
        return unreadable_directory_response(error)
    if not stat.S_ISDIR(mode):
        return JsonResponse(missing_error, status=404)
    return None


def unreadable_directory_response(error):
    """Build the error response for a directory the OS refuses to read."""
    reason = error.strerror or str(error)
    return JsonResponse(
        ui_error(f"Cannot read this directory: {reason}", 'backend.file_tree.directory_unreadable', {'reason': reason}),
        status=403 if isinstance(error, PermissionError) else 503,
    )


def validate_path(project_id, dir_path, session_id=None):
    """Validate that a directory path is allowed for a given project and optional session.

    When session_id is provided, also checks session-specific directories (cwd, git_directory).
    When the project is a git worktree, the main repository's directories are
    allowed too (see twicc.roots.allowed_base_dirs).

    Checks that:
    1. The project exists (and the session exists and is associated, if provided).
    2. The requested path is within one of the allowed base directories (see
       twicc.roots.allowed_base_dirs): the project git_root/directory, the
       session's cwd and git_directory, and — for a worktree — the main repo's
       directories.

    Returns (session, dir_path, error_response) where error_response is None on success.
    Session is None when no session_id is provided.

    Does not touch the filesystem for ``dir_path``: a caller that needs an
    existing directory runs :func:`check_directory` off the shared thread
    (``DIRECTORY_WAITS``), as ``views._validate_directory`` does.
    """
    try:
        project = Project.objects.get(id=project_id)
    except Project.DoesNotExist:
        raise Http404(ui_message_text("Project not found", "backend.projects.not_found"))

    session = None
    if session_id:
        try:
            session = Session.objects.get(id=session_id, project_id=project_id)
        except Session.DoesNotExist:
            raise Http404(ui_message_text("Session not found", "backend.file_tree.session_not_found"))

    if not dir_path:
        return session, None, JsonResponse(ui_error("Missing 'path' query parameter", 'backend.file_tree.path_required'), status=400)

    dir_path = os.path.normpath(dir_path)

    # Build list of allowed base directories. For a git worktree, the main
    # repository's directories are included too (fetched here for the helper).
    parent = None
    if project.worktree_of_id:
        parent = Project.objects.filter(id=project.worktree_of_id).first()
    allowed_bases = allowed_base_dirs(project, session, parent)

    # Check that the requested path is within at least one allowed base
    path_allowed = False
    for base in allowed_bases:
        try:
            common = os.path.commonpath([base, dir_path])
            if common == base:
                path_allowed = True
                break
        except ValueError:
            continue

    if not path_allowed:
        return session, dir_path, JsonResponse(
            ui_error('Path is outside the allowed directories', 'backend.file_tree.path_outside_allowed'), status=403
        )

    return session, dir_path, None


def get_directory_tree(dir_path, show_hidden=False, show_ignored=False, directories_only=False):
    """Build a directory tree using BFS with a node budget.

    Returns a dict with the tree structure:
        {
            "name": "root-dir-name",
            "type": "directory",
            "loaded": true,
            "is_git": true,
            "children": [
                {"name": "file.py", "type": "file"},
                {"name": "subdir", "type": "directory", "loaded": false},
            ]
        }

    Directories with "loaded": true have their full children list.
    Directories with "loaded": false have no children — the frontend should
    fetch them on demand by calling the endpoint with their path.
    The root-level "is_git" flag indicates if the directory is in a git repo.

    The requested directory is always read in full; its failure raises OSError.
    Subdirectories are read ahead only within the node and time budgets, and
    never on a FUSE or network filesystem. One that cannot be read stays a
    "loaded": false stub: requesting it reports the reason.
    """
    # ── Git-ignore filtering ─────────────────────────────────────────────────
    # Detect whether we're in a git repo. If so, we'll use "git check-ignore"
    # to filter out gitignored entries from each directory listing.

    git_root = None
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=dir_path,
            capture_output=True,
            text=True,
            timeout=5,
            env=read_only_git_env(),
        )
        if result.returncode == 0:
            git_root = result.stdout.strip()
    except (subprocess.TimeoutExpired, OSError):
        pass

    def filter_gitignored(abs_paths):
        """Filter out gitignored paths using git check-ignore.

        Takes a list of absolute paths, returns the set of paths that are
        NOT ignored. Directories should have a trailing slash for correct
        matching of directory-only gitignore patterns.
        """
        if not git_root or not abs_paths:
            return set(abs_paths)
        try:
            result = subprocess.run(
                ["git", "check-ignore", "--stdin"],
                cwd=git_root,
                input="\n".join(abs_paths),
                capture_output=True,
                text=True,
                timeout=5,
                env=read_only_git_env(),
            )
            ignored = set(result.stdout.strip().split("\n")) if result.stdout.strip() else set()
            return set(abs_paths) - ignored
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return set(abs_paths)

    def list_directory(abs_dir_path):
        """List one directory level, returning sorted (name, type) pairs.

        Respects show_hidden and show_ignored options from the outer scope.
        Directories are sorted first (case-insensitive), then files.
        """
        entries = []
        with os.scandir(abs_dir_path) as it:
            for entry in it:
                if not show_hidden and entry.name.startswith("."):
                    continue
                entries.append(entry)

        if not entries:
            return []

        def is_directory(entry):
            try:
                return entry.is_dir(follow_symlinks=False)
            except OSError:
                return False

        # Filter gitignored entries in a single batch call
        if git_root and not show_ignored:
            # Build absolute paths for check-ignore; add trailing / for dirs
            path_map = {}
            for entry in entries:
                check_path = entry.path + "/" if is_directory(entry) else entry.path
                path_map[check_path] = entry
            not_ignored = filter_gitignored(list(path_map.keys()))
            entries = [path_map[p] for p in not_ignored]

        # Sort: directories first, then files, both alphabetically case-insensitive
        result = []
        for entry in entries:
            result.append((entry.name, "directory" if is_directory(entry) else "file"))
        result.sort(key=lambda x: (0 if x[1] == "directory" else 1, x[0].lower()))
        if directories_only:
            result = [(name, typ) for name, typ in result if typ == "directory"]
        return result

    # ── BFS tree construction with node budget ───────────────────────────────
    # Start with the root directory. Read its children (one level). For each
    # child directory, queue it for expansion. Process the queue in BFS order.
    # Once the node count reaches the threshold, stop expanding — all remaining
    # queued directories stay as "loaded": false.

    tree = {
        "name": os.path.basename(dir_path) or dir_path,
        "type": "directory",
        "loaded": True,
        "is_git": git_root is not None,
        "children": [],
    }
    node_count = 0
    mounts = _mounted_filesystems()
    deadline = time.monotonic() + READ_AHEAD_SECONDS

    def make_stub(node):
        node["loaded"] = False
        del node["children"]

    # Queue entries: (absolute_path, resolved_path, tree_node_to_populate)
    expand_queue = deque()
    expand_queue.append((dir_path, os.path.realpath(dir_path), tree))

    while expand_queue:
        current_abs_path, current_real_path, current_node = expand_queue.popleft()
        is_root = current_node is tree

        # If a budget was exhausted after this node was queued, convert it
        # to a stub — don't waste I/O reading its children.
        if not is_root and (node_count > NODE_THRESHOLD or time.monotonic() > deadline):
            make_stub(current_node)
            continue

        try:
            children_entries = list_directory(current_abs_path)
        except OSError:
            if is_root:
                raise
            make_stub(current_node)
            continue

        for name, entry_type in children_entries:
            node_count += 1

            if entry_type == "directory":
                child_abs_path = os.path.join(current_abs_path, name)
                child_real_path = os.path.join(current_real_path, name)
                if node_count <= NODE_THRESHOLD and not _is_on_slow_filesystem(child_real_path, mounts):
                    # Budget available: create as loaded, queue for expansion
                    child_node = {"name": name, "type": "directory", "loaded": True, "children": []}
                    current_node["children"].append(child_node)
                    expand_queue.append((child_abs_path, child_real_path, child_node))
                else:
                    # Budget exhausted or slow filesystem: stub, no expansion
                    current_node["children"].append({"name": name, "type": "directory", "loaded": False})
            else:
                current_node["children"].append({"name": name, "type": "file"})

    return tree


def search_files(dir_path, query, max_results=50, show_hidden=False, show_ignored=False):
    """Search for files matching a query.

    Two search modes:
    - Segment fuzzy (default): the query is split by '/' into tokens, and
      each token must fuzzy-match (subsequence) a path segment name.
      Matched segments must appear in order but can skip intermediate ones.
      E.g. for "foo/bar/toto": "f/t" matches (f→foo, t→toto),
      "fo" matches (fo→foo), "fbt" does NOT match (no single segment matches).
    - Exact substring: if the query starts with a quote (' or "), the rest is
      matched as a contiguous substring. A trailing matching quote is stripped.
      E.g. "foo => *foo*, "foo" => *foo*, 'bar => *bar*.

    Returns a dict with the tree structure containing only branches leading
    to matching files, plus total/truncated metadata:
        {
            "name": "<root dir name>",
            "type": "directory",
            "loaded": true,
            "children": [ ... ],
            "total": 5,
            "truncated": false
        }

    Results are sorted by best match (filename match > contiguous > shorter path),
    then the top N are assembled into a tree.
    """
    root_name = os.path.basename(dir_path) or dir_path

    if not query:
        return {
            "name": root_name, "type": "directory", "loaded": True,
            "children": [], "total": 0, "truncated": False,
        }

    # Get all file paths
    git_cmd = ["git", "ls-files", "--cached", "--others"]
    if not show_ignored:
        git_cmd.append("--exclude-standard")
    try:
        result = subprocess.run(
            git_cmd,
            cwd=dir_path,
            capture_output=True,
            text=True,
            timeout=10,
            env=read_only_git_env(),
        )
        if result.returncode == 0:
            file_paths = [line for line in result.stdout.strip().split("\n") if line]
        else:
            file_paths = None
    except (subprocess.TimeoutExpired, FileNotFoundError):
        file_paths = None

    if file_paths is None:
        # Fallback: walk filesystem (limit to 50k files)
        file_paths = []
        max_files = 50000
        for root, dirs, files in os.walk(dir_path):
            if not show_hidden:
                dirs[:] = [d for d in dirs if not d.startswith(".")]
            rel_root = os.path.relpath(root, dir_path)
            for f in files:
                if not show_hidden and f.startswith("."):
                    continue
                if rel_root == ".":
                    file_paths.append(f)
                else:
                    file_paths.append(os.path.join(rel_root, f))
                if len(file_paths) >= max_files:
                    break
            if len(file_paths) >= max_files:
                break

    # Filter hidden files from git output if not showing hidden
    if not show_hidden and file_paths:
        file_paths = [
            fp for fp in file_paths
            if not any(part.startswith(".") for part in fp.split(os.sep))
        ]

    # Determine search mode: exact substring vs subsequence.
    # If query starts with a quote (' or "), use exact substring matching.
    # A trailing matching quote is stripped but not searched for.
    # Examples: foo => *f*o*o*  |  "foo => *foo*  |  "foo" => *foo*
    exact_mode = False
    if query and query[0] in ('"', "'"):
        exact_mode = True
        quote_char = query[0]
        query = query[1:]  # strip leading quote
        if query and query[-1] == quote_char:
            query = query[:-1]  # strip trailing matching quote
        if not query:
            return {
                "name": root_name, "type": "directory", "loaded": True,
                "children": [], "total": 0, "truncated": False,
            }

    lower_query = query.lower()
    scored_results = []

    for fp in file_paths:
        lower_fp = fp.lower()

        if exact_mode:
            # Exact substring match
            if lower_query not in lower_fp:
                continue
        else:
            # Segment-based fuzzy match: split query and path by '/' separators.
            # Each query token must fuzzy-match (subsequence) a path segment,
            # and matched segments must appear in order (but can skip segments).
            query_tokens = [t for t in lower_query.split("/") if t]
            if not query_tokens:
                continue
            path_segments = lower_fp.split("/")
            seg_idx = 0
            matched = True
            for token in query_tokens:
                found = False
                while seg_idx < len(path_segments):
                    segment = path_segments[seg_idx]
                    seg_idx += 1
                    # Check if token is a subsequence of this segment
                    ti = 0
                    for ch in segment:
                        if ti < len(token) and ch == token[ti]:
                            ti += 1
                    if ti == len(token):
                        found = True
                        break
                if not found:
                    matched = False
                    break
            if not matched:
                continue

        # Score: prefer filename matches over path matches, shorter paths, consecutive chars
        filename = os.path.basename(fp).lower()

        if exact_mode:
            filename_match = lower_query in filename
        else:
            # Bonus for matching in filename portion: check if a single-token query
            # fuzzy-matches the filename alone (multi-token queries can't match a single segment)
            filename_match = False
            if len(query_tokens) == 1:
                ti = 0
                for ch in filename:
                    if ti < len(query_tokens[0]) and ch == query_tokens[0][ti]:
                        ti += 1
                filename_match = ti == len(query_tokens[0])

        # Bonus for consecutive character matches (contiguous substring)
        contiguous_bonus = 1 if lower_query in lower_fp else 0

        # Score: filename match > contiguous > shorter path
        score = (
            (1 if filename_match else 0),  # filename match first
            contiguous_bonus,               # contiguous match second
            -len(fp),                       # shorter paths preferred
        )
        scored_results.append((score, fp))

    # Sort by score (best first) then take top N
    scored_results.sort(key=lambda x: x[0], reverse=True)
    total = len(scored_results)
    truncated = total > max_results
    result_paths = [fp for _, fp in scored_results[:max_results]]

    # Build a tree from the matching paths (same format as directory-tree)
    tree = {"name": root_name, "type": "directory", "loaded": True, "children": []}
    dir_nodes = {}  # "path/segments" -> node dict

    for fp in result_paths:
        parts = fp.replace("\\", "/").split("/")

        # Create all parent directories
        for i in range(len(parts) - 1):
            dir_key = "/".join(parts[: i + 1])
            if dir_key not in dir_nodes:
                parent_key = "/".join(parts[:i]) if i > 0 else None
                parent_node = dir_nodes[parent_key] if parent_key else tree
                new_dir = {"name": parts[i], "type": "directory", "loaded": True, "children": []}
                parent_node["children"].append(new_dir)
                dir_nodes[dir_key] = new_dir

        # Add the file itself
        parent_key = "/".join(parts[:-1]) if len(parts) > 1 else None
        parent_node = dir_nodes[parent_key] if parent_key else tree
        parent_node["children"].append({"name": parts[-1], "type": "file"})

    # Sort children: directories first (alphabetically), then files (alphabetically)
    def sort_children(node):
        if "children" in node:
            node["children"].sort(key=lambda c: (0 if c["type"] == "directory" else 1, c["name"].lower()))
            for child in node["children"]:
                sort_children(child)

    sort_children(tree)

    tree["total"] = total
    tree["truncated"] = truncated

    return tree
