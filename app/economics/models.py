"""Economics module models and index bootstrap helpers."""


def ensure_indexes(db):
    profiles = db.cost_profiles
    profiles.create_index("profileCode", unique=True, name="ux_cost_profile_code")
    profiles.create_index("scopeType", name="ix_cost_profile_scope_type")
    profiles.create_index("scopeRefId", name="ix_cost_profile_scope_ref_id")
    profiles.create_index("scopeRefCode", name="ix_cost_profile_scope_ref_code")
    profiles.create_index("isActive", name="ix_cost_profile_active")
    profiles.create_index("updatedAt", name="ix_cost_profile_updated_at")

    snapshots = db.cost_estimate_snapshots
    snapshots.create_index("planRunId", name="ix_cost_snapshot_plan_run")
    snapshots.create_index("tripProposalId", name="ix_cost_snapshot_trip_plan")
    snapshots.create_index("tripId", name="ix_cost_snapshot_trip")
    snapshots.create_index("laneId", name="ix_cost_snapshot_lane")
    snapshots.create_index("estimatedAt", name="ix_cost_snapshot_estimated_at")
    snapshots.create_index(
        [("tripProposalId", 1), ("tripId", 1)],
        unique=True,
        name="ux_cost_snapshot_plan_trip",
    )
