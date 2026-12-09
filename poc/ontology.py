"""Closed ontology. Edge direction convention: src DEPENDS ON / IS DEFINED IN TERMS OF dst.
So "what is impacted if X changes?" = reverse traversal (edges whose dst == X, then their src, ...)."""

ENTITY_TYPES = ["org", "platform", "module", "journey", "rule", "service", "api", "topic", "product",
                "variant", "status", "lifecycle", "route", "allocation", "class", "role", "concept",
                "initiative", "decision", "incident", "flag", "doc"]

# Structural relations (deterministic: from code or from structured fields in docs)
STRUCT_RELS = ["PART_OF",        # module/journey/rule/service -> parent
               "IMPLEMENTS",     # api -> journey
               "EXPOSES",        # service -> api
               "TRIGGERED_BY",   # receiver -> sender (integration hop / call / event)
               "PUBLISHES",      # service -> topic
               "CONSUMES",       # service -> topic
               "USES",           # journey -> topic
               "APPLIES_TO",     # rule/journey -> product
               "TARGETS",        # initiative -> product/platform
               "VARIANT_OF",     # variant -> product
               "HAS_FLAG",       # service -> flag
               "CALLS",          # service -> service (from code)
               "IN_CLASS",       # product -> class:secured / class:unsecured
               "REFERENCES"]     # doc -> doc

# Business claims: "functional" facts where sources may disagree (used for conflict detection)
CLAIM_RELS = ["LIFECYCLE", "FCU_ROUTE", "ALLOCATION_MODEL", "MANAGER_REVIEW_ON"]

# Soft relations: from entity mentions in text (one line is enough to connect two docs)
SOFT_RELS = ["REFERS_TO",  # anchor (journey/rule/module/...) -> mentioned entity
             "MENTIONS"]   # doc -> mentioned entity

IMPACT_RELS = STRUCT_RELS + CLAIM_RELS + SOFT_RELS
NEIGHBOR_RELS = [r for r in STRUCT_RELS + CLAIM_RELS if r != "REFERENCES"]

# Rules every ACTIVE product (lifecycle LIVE or PILOT) must have, otherwise it is reported as a gap
REQUIRED_PRODUCT_CLAIMS = ["FCU_ROUTE", "ALLOCATION_MODEL", "MANAGER_REVIEW_ON"]
ACTIVE_LIFECYCLES = ["lifecycle:live", "lifecycle:pilot"]

# Markdown table column -> claim relation (the product catalogue is structured master data)
TABLE_COLUMNS = {
    "lifecycle": ("LIFECYCLE", "lifecycle"),
    "fcu route": ("FCU_ROUTE", "route"),
    "sampler allocation": ("ALLOCATION_MODEL", "allocation"),
    "manager review on": ("MANAGER_REVIEW_ON", None),   # values resolved to status entities
    "secured": ("IN_CLASS", "class"),
}
EMPTY_VALUES = {"", "-", "tbd", "n/a", "na", "not documented"}

ORIGIN_RANK = {"code": 3, "structured": 2, "mention": 1}
CONF_RANK = {"VERIFIED": 4, "OBSERVED": 3, "INFERRED": 2, "MENTION": 1}

# Aliases from YAML alias lists that are too generic to link on their own
GENERIC_ALIASES = {"manager", "sampler", "agency", "scrutiny", "sampling", "allocation", "mis", "login",
                   "review stage", "submit case", "return case", "fcu report", "sanction", "underwriting",
                   "verification stage", "case outcome", "agency tray", "fcu", "lvs", "prism", "loanguard",
                   "leo", "cds", "field verification"}

# Impact direction. Default: src depends on dst, so a change to dst impacts src.
# Exceptions: impact flows src -> dst (a changed rule/journey changes its module; a publisher's change reaches the topic).
IMPACT_UPWARD = {"PART_OF", "PUBLISHES"}
# Containers too broad to propagate impact into (everything is PART_OF a platform)
NO_IMPACT_INTO = {"platform", "org", "doc"}
