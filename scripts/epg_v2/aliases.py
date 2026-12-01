"""Explicit, provider-scoped EPG channel aliases."""

from dataclasses import dataclass


@dataclass(frozen=True)
class AliasRule:
    site: str
    site_id: str
    source_id: str
    target_id: str


# No production aliases until schedule verification.
APPROVED_ALIASES = ()


class AliasMatcher:

    def __init__(self, ids, rules=APPROVED_ALIASES):
        self.ids = set(ids)
        self.catalog = {}
        self.emitted = {}

        for rule in rules:
            values = (
                rule.site,
                rule.site_id,
                rule.source_id,
                rule.target_id
            )

            if not all(
                isinstance(v, str)
                and v.strip()
                and v == v.strip()
                for v in values
            ):
                raise ValueError("Invalid alias rule")

            if rule.source_id == rule.target_id:
                raise ValueError("Redundant alias")

            keys = (
                (self.catalog,
                 (rule.site, rule.site_id)),
                (self.emitted,
                 (rule.site, rule.source_id))
            )

            for mapping, key in keys:
                previous = mapping.get(key)

                if previous and previous != rule:
                    raise ValueError(
                        f"Conflicting alias: {key}"
                    )

                mapping[key] = rule

    def resolve(self, rule):
        if rule is None:
            return None

        if rule.target_id not in self.ids:
            return None

        # Preserve the original exact channel identity.
        if rule.source_id in self.ids:
            return None

        return rule.target_id

    def match_catalog(self, site, site_id, xmltv_id):
        if xmltv_id in self.ids:
            return xmltv_id

        rule = self.catalog.get((site, site_id))

        if rule is None:
            return None

        # Reject changed provider channel identities.
        if xmltv_id and xmltv_id != rule.source_id:
            return None

        return self.resolve(rule)

    def match_emitted(self, site, source_id):
        if source_id in self.ids:
            return source_id

        return self.resolve(
            self.emitted.get((site, source_id))
        )


# Verified broadcast mappings.
# Explicit opt-in; not enabled in APPROVED_ALIASES.
PRIORITY_CHANNEL_ALIASES = (
    AliasRule(
        "singtel.com",
        "5226",
        "CartoonNetworkAsia.sg@SD",
        "CartoonNetworkAsia.sg@HD"
    ),
    AliasRule(
        "starhubtvplus.com",
        "753cf54a-a4a2-4723-8709-c8ce14ec8254",
        "CartoonNetworkAsia.sg@SD",
        "CartoonNetworkAsia.sg@HD"
    ),
    AliasRule(
        "tvinsider.com",
        "metv-toons",
        "metv-toons",
        "MeTVToons.us@SD"
    )
)
