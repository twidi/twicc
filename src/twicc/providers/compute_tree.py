"""Read native membership separately from launcher ancestry and source eligibility."""

from typing import NamedTuple

from django.db.models import Q

from twicc.core.models import AgentLink, Session, SessionType
from twicc.core.prepared_queries import PreparedList, PreparedValues


class NativeTreeError(ValueError):
    """Malformed tree evidence prevents this attempt; later discovery can repair it."""


class NativeTree(NamedTuple):
    root_id: str
    member_ids: tuple[str, ...]
    ordered_source_ids: tuple[str, ...]
    source_levels: tuple[tuple[str, ...], ...] = ()


# The reads of every tree load (each statistics batch, each tree compute selection), compiled once
# (``twicc.core.prepared_queries``). Their rows go to sets and dicts: no ordering.
_PARENT = PreparedValues(
    lambda session_id: Session.objects.filter(pk=session_id).order_by().values_list('parent_session_id'),
    session_id='\0prepared-session',
)
_CHILDREN = PreparedValues(
    lambda parents: Session.objects.filter(parent_session_id__in=parents).order_by().values_list('id'),
    parents=PreparedList(str),
)
_LAUNCHERS = PreparedValues(
    lambda agents: AgentLink.objects.filter(agent_id__in=agents).values_list('agent_id', 'session_id'),
    agents=PreparedList(str),
)
_MTIMES = PreparedValues(
    lambda ids: Session.objects.filter(pk__in=ids).order_by().values_list('id', 'mtime'), ids=PreparedList(str),
)


def _parent_session_id(session_id: str) -> str | None:
    if not isinstance(session_id, str):
        return Session.objects.values_list('parent_session_id', flat=True).get(pk=session_id)
    rows = _PARENT(session_id=session_id)
    if not rows:
        raise Session.DoesNotExist('Session matching query does not exist.')
    return rows[0][0]


def resolve_native_root(session_id: str) -> str:
    """Follow native membership only; separately spawned sessions remain roots."""
    seen = set()
    while True:
        if session_id in seen:
            raise NativeTreeError(f'Native membership cycle at {session_id}')
        seen.add(session_id)
        parent = _parent_session_id(session_id)
        if parent is None:
            return session_id
        session_id = parent


def resolve_native_roots(session_ids) -> dict[str, str]:
    """Resolve an inventory with bulk ancestor reads; omit missing/cyclic paths."""
    candidates = set(session_ids)
    parents = {}
    frontier = candidates
    while frontier:
        rows = dict(Session.objects.filter(pk__in=frontier).values_list('id', 'parent_session_id'))
        parents.update(rows)
        frontier = {parent for parent in rows.values() if parent is not None and parent not in parents}

    resolved = {}
    for session_id in sorted(candidates):
        path = set()
        cursor = session_id
        while cursor not in resolved:
            if cursor in path or cursor not in parents:
                root = None
                break
            path.add(cursor)
            parent = parents[cursor]
            if parent is None:
                root = cursor
                break
            cursor = parent
        else:
            root = resolved[cursor]
        for member in path:
            resolved[member] = root
    return {sid: resolved[sid] for sid in candidates if resolved.get(sid) is not None}


def native_tree_links(root_id: str) -> tuple[set[str], dict[str, str]]:
    """The members of a native root and their validated launcher parents (a member without one has none).

    The first half of :func:`load_native_tree`, which orders them with :func:`order_native_tree`.
    """
    if resolve_native_root(root_id) != root_id:
        raise NativeTreeError(f'{root_id} is not a native root')
    members = {root_id}
    frontier = {root_id}
    while frontier:
        children = {row[0] for row in _CHILDREN(parents=frontier)}
        if children & members:
            raise NativeTreeError(f'Native membership cycle in {root_id}')
        members.update(children)
        frontier = children

    parents = {}
    for child, parent in _LAUNCHERS(agents=members):
        if child == root_id and parent not in members:
            # Independently spawned roots keep their own native boundary.
            continue
        if parent not in members or child == root_id:
            raise NativeTreeError(f'Conflicting launcher membership for {child}')
        if child in parents and parents[child] != parent:
            raise NativeTreeError(f'Conflicting launcher parents for {child}')
        parents[child] = parent
    return members, parents


def load_native_tree(root_id: str) -> NativeTree:
    """Reload database membership and sort deepest known launcher children first."""
    members, parents = native_tree_links(root_id)
    return order_native_tree(root_id, members, parents, dict(_MTIMES(ids=members)))


def order_native_tree(root_id: str, members: set[str], parents: dict[str, str],
                      mtimes: dict[str, float]) -> NativeTree:
    """Sort the members of :func:`native_tree_links` deepest known launcher children first."""
    depths = {root_id: 0}
    for member in sorted(members):
        path = []
        seen = set()
        cursor = member
        while cursor not in depths:
            if cursor in seen:
                raise NativeTreeError(f'Launcher cycle in {root_id} at {cursor}')
            seen.add(cursor)
            path.append(cursor)
            cursor = parents.get(cursor, root_id)
        depth = depths[cursor]
        for child in reversed(path):
            depth += 1
            depths[child] = depth

    ordered = tuple(sorted(members - {root_id}, key=lambda sid: (-depths[sid], -mtimes[sid], sid)))
    levels = tuple(
        tuple(sid for sid in ordered if depths[sid] == depth)
        for depth in sorted({depths[sid] for sid in ordered}, reverse=True)
    )
    return NativeTree(root_id, (root_id, *sorted(members - {root_id})), (*ordered, root_id), (*levels, (root_id,)))


def select_outdated_roots(provider: str, compute_version: int) -> tuple[str, ...]:
    """Rank outdated native roots by their own source time, without age gating."""
    return tuple(Session.objects.filter(
        Q(compute_version__isnull=True) | Q(compute_version__lt=compute_version),
        provider=provider, type=SessionType.SESSION, parent_session__isnull=True,
    ).order_by('-mtime', 'id').values_list('id', flat=True))


def _outdated_native_roots(provider: str, compute_version: int, excluded_root_ids):
    """Keep the positive native-root predicate aligned with its partial index."""
    return Session.objects.filter(
        Q(compute_version__isnull=True) | Q(compute_version__lt=compute_version),
        provider=provider, type=SessionType.SESSION, parent_session__isnull=True,
    ).exclude(pk__in=excluded_root_ids)


def _outdated_root_query(provider, compute_version, cutoff, excluded_root_ids=()):
    return _outdated_native_roots(provider, compute_version, excluded_root_ids).filter(
        mtime__lte=cutoff,
    ).order_by('-mtime').values_list('id', flat=True)


def _root_eligibility_query(provider, compute_version, cutoff, excluded_root_ids=()):
    return _outdated_native_roots(provider, compute_version, excluded_root_ids).filter(
        mtime__gt=cutoff,
    ).order_by('mtime').values_list('mtime', flat=True)


# Every selection pass reads both, and the Codex one runs at each live Codex slice. Without an
# excluded root (the usual case), their SQL is compiled once (``twicc.core.prepared_queries``).
_SAMPLES = {'provider': '\0prepared-provider', 'compute_version': 987_654_321, 'cutoff': 1_234_567.5}
_OUTDATED_ROOT = PreparedValues(lambda **values: _outdated_root_query(**values)[:1], **_SAMPLES)
_ROOT_ELIGIBILITY = PreparedValues(lambda **values: _root_eligibility_query(**values)[:1], **_SAMPLES)


def select_outdated_root(
    provider: str, compute_version: int, *, cutoff: float, excluded_root_ids=(),
) -> str | None:
    """Admit one stable native root through the ordered partial index."""
    if excluded_root_ids:
        return _outdated_root_query(provider, compute_version, cutoff, excluded_root_ids).first()
    rows = _OUTDATED_ROOT(provider=provider, compute_version=compute_version, cutoff=cutoff)
    return rows[0][0] if rows else None


def select_outdated_member_roots(provider: str, compute_version: int, *, batch_size: int = 200) -> set[str]:
    """Return the native roots of outdated members, whatever the roots' own version.

    A version bump makes every member outdated: resolve them in bounded batches.
    """
    member_ids = list(Session.objects.filter(
        Q(compute_version__isnull=True) | Q(compute_version__lt=compute_version),
        provider=provider, parent_session__isnull=False,
    ).values_list('id', flat=True))
    roots = set()
    for offset in range(0, len(member_ids), batch_size):
        roots.update(resolve_native_roots(member_ids[offset:offset + batch_size]).values())
    return roots


def next_root_eligibility(
    provider: str, compute_version: int, *, cutoff: float, excluded_root_ids=(),
) -> float | None:
    """Probe the earliest recent-root deadline after eligible roots run out."""
    from twicc.providers.compute_selection import COMPUTE_MIN_SOURCE_AGE_SECONDS

    if excluded_root_ids:
        mtime = _root_eligibility_query(provider, compute_version, cutoff, excluded_root_ids).first()
    else:
        rows = _ROOT_ELIGIBILITY(provider=provider, compute_version=compute_version, cutoff=cutoff)
        mtime = rows[0][0] if rows else None
    return None if mtime is None else mtime + COMPUTE_MIN_SOURCE_AGE_SECONDS
