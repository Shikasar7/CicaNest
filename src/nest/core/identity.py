"""Project the shared set of platform-qualified account IDs into a conversation's sender IDs."""

from __future__ import annotations

from nest.core.events import ChannelRef
from nest.storage.slang import DESK_GROUP, group_key_of


def is_desk_group(ref: ChannelRef) -> bool:
    return ref.kind == "group" and ref.id.startswith(DESK_GROUP)


def sender_ids(accounts: set[str], where: ChannelRef | str) -> set[str]:
    """A channel, group key or platform. Bare legacy account sets are QQ-only.

    Desk groups use full bot IDs, but older stored rows only have the local part.
    The literal 'desk' is reserved for the human typing here.
    """
    key = group_key_of(where) if isinstance(where, ChannelRef) else where
    if key.startswith(f"desk:group:{DESK_GROUP}"):
        return (accounts | {a.partition(":")[2] for a in accounts if ":" in a}) - {"desk"}
    platform = key.partition(":")[0]
    return {
        a.partition(":")[2] if ":" in a else a
        for a in accounts
        if a.startswith(f"{platform}:") or (":" not in a and platform == "qq")
    }
