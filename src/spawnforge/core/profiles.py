"""Small, explicit inheritance model for user and mod profiles."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ModProfile:
    profile_id: str
    display_name: str
    adapter_id: str
    parent_id: str | None = None
    settings: dict[str, str] = field(default_factory=dict)


class ProfileRegistry:
    def __init__(self, profiles: list[ModProfile] | None = None) -> None:
        self._profiles = {profile.profile_id: profile for profile in profiles or []}

    def add(self, profile: ModProfile) -> None:
        if profile.profile_id in self._profiles:
            raise ValueError(f"Profile already exists: {profile.profile_id}")
        self._profiles[profile.profile_id] = profile

    def resolve(self, profile_id: str) -> ModProfile:
        """Merge parent settings first; child values override parent values."""
        if profile_id not in self._profiles:
            raise KeyError(profile_id)
        chain: list[ModProfile] = []
        seen: set[str] = set()
        current: ModProfile | None = self._profiles[profile_id]
        while current is not None:
            if current.profile_id in seen:
                raise ValueError(f"Profile inheritance cycle at {current.profile_id}")
            seen.add(current.profile_id)
            chain.append(current)
            current = self._profiles.get(current.parent_id) if current.parent_id else None
        merged: dict[str, str] = {}
        for item in reversed(chain):
            merged.update(item.settings)
        leaf = chain[0]
        return ModProfile(leaf.profile_id, leaf.display_name, leaf.adapter_id, leaf.parent_id, merged)


def built_in_profiles() -> ProfileRegistry:
    """Register adapter identities, without claiming game-specific parsing support."""
    ids = ("soc", "clear-sky", "cop", "coc", "anomaly", "custom-xray")
    return ProfileRegistry([ModProfile(item, item.replace("-", " ").title(), item) for item in ids])
