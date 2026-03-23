"""
Facilities collection — document shape
───────────────────────────────────────
{
    "_id":                        ObjectId,
    "facilityCode":               str,        # unique business key, e.g. "BUH-HUB-01"
    "name":                       str,
    "facilityType":               str,        # FacilityType enum value
    "countryCode":                str,        # ISO 3166-1 alpha-2, e.g. "RO"
    "city":                       str,
    "address":                    str | None,
    "latitude":                   float | None,
    "longitude":                  float | None,
    "timezone":                   str | None,  # IANA tz name, e.g. "Europe/Bucharest"
    "isActive":                   bool,
    "defaultInboundCutoffTime":   str | None,  # "HH:MM"
    "defaultOutboundCutoffTime":  str | None,  # "HH:MM"
    "defaultSortWindowStart":     str | None,  # "HH:MM"
    "defaultSortWindowEnd":       str | None,  # "HH:MM"
    "createdAt":                  datetime,
    "updatedAt":                  datetime,
}

Recommended indexes (run ensure_indexes() once after first deploy):
    db.facilities.create_index("facilityCode", unique=True)
"""

"""
Lanes collection — document shape
──────────────────────────────────
{
    "_id":                     ObjectId,
    "laneCode":                str,         # unique business key, e.g. "BUH-CLJ-LH"
    "originFacilityId":        ObjectId,    # ref → facilities._id
    "destinationFacilityId":   ObjectId,    # ref → facilities._id
    "laneType":                str,         # LaneType enum value
    "isActive":                bool,
    "defaultDistanceKm":       float | None,
    "defaultDurationMin":      int   | None,
    "defaultMinLoadFactor":    float | None,  # 0.0 – 1.0
    "defaultMaxWaitMin":       int   | None,
    "supportsPremiumProtection": bool,
    "supportsReroute":         bool,
    "priorityRank":            int   | None,
    "createdAt":               datetime,
    "updatedAt":               datetime,
}

Recommended indexes (add to ensure_indexes()):
    db.lanes.create_index("laneCode", unique=True)
    db.lanes.create_index("originFacilityId")
    db.lanes.create_index("destinationFacilityId")
"""

from app.extensions import get_db


def ensure_indexes():
    """Create required collection indexes. Run once on setup."""
    db = get_db()
    db.facilities.create_index("facilityCode", unique=True)
    db.lanes.create_index("laneCode", unique=True)
    db.lanes.create_index("originFacilityId")
    db.lanes.create_index("destinationFacilityId")

