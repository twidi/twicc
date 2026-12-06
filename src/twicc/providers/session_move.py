"""Provider control results for moving an existing session without a turn."""

from typing import Literal, NamedTuple

from twicc.core.services.session_move_targets import MoveTarget
from twicc.paths import project_id_for_move
from twicc.projectless import is_projectless, session_folder_of

type MoveLocation = Literal["source", "destination", "other", "unknown"]


class ProviderMoveResult(NamedTuple):
    kind: Literal["applied", "busy", "needs_trust", "uncertain", "failed"]
    directory: str | None = None
    trust_root: str | None = None


def classify_directory(target: MoveTarget, directory: str | None) -> MoveLocation:
    if not directory:
        return "unknown"
    if directory == target.destination_directory:
        return "destination"
    if directory == target.source_directory:
        return "source"
    if is_projectless(target.source_id):
        # The agent can run in a subdirectory of its session folder.
        if target.source_directory is not None and session_folder_of(directory) == target.source_directory:
            return "source"
        return "other"
    if target.source_directory is None and project_id_for_move(target.provider, directory) == target.source_id:
        return "source"
    return "other"
