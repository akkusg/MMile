# Middle Mile Platform Context

## Project Summary
This project is a **middle-mile operations platform** for a large parcel delivery company, likely similar to FAN Courier.

The system should manage and monitor parcel movement between:
- hubs
- depots
- gateways
- overflow yards
- selected replenishment nodes

This is **not** a customer-facing tracking portal.
This is **not** a last-mile courier routing system.
This is **not** a warehouse management system.

It is an internal operational platform for:
- transfer planning
- trip execution
- hub coordination
- exception management
- visibility and control tower operations

---

## Technology Constraints

### Backend
- Python
- Flask
- MongoDB
- Keep architecture simple
- No Redis
- No Celery unless absolutely necessary later
- Prefer modular monolith, not microservices
- Start with standard Flask blueprints
- Use server-rendered templates where practical

### Frontend
- Flask templates
- HTML
- Bootstrap 5
- Vanilla JavaScript where needed
- Avoid complex frontend frameworks
- Keep screens operational, clear, and fast to build

### General
- Clean, maintainable code
- Strong naming consistency
- Clear modular separation
- Full auditability for key actions
- State transitions must be explicit and validated
- Build incrementally

---

## Product Goal
The goal is to give operations teams visibility and control over the middle-mile network, especially:
- nightly linehaul planning
- feeder planning
- dispatch execution
- trip monitoring
- ETA risk detection
- connection risk detection
- overload detection
- underfilled trip decisions
- arrival/unload reconciliation
- exception handling

---

## Core Users
Main user roles:
- Network Planning Manager
- Middle-Mile Planner
- Hub Operations Manager
- Depot Operations Manager
- Dock Supervisor
- Transport Coordinator
- Control Tower Operator
- Exception Manager
- Operations Analyst
- System Administrator

---

## Tier 1 Scope
Build the system first around these workflows:

1. Standard nightly lane planning
2. Daily hub-to-depot wave planning
3. Trip release and dispatch confirmation
4. In-transit tracking and ETA refresh
5. Arrival, unload, and closure
6. Missed connection detection
7. Origin hub overload
8. Destination hub overload
9. Underfilled trip decision
10. Late inbound threatens morning depot release

Do not try to build all future scenarios immediately.

---

## Product Modules
The platform should be a **modular monolith** with these logical modules:

1. network
2. planning
3. dispatch
4. monitoring
5. hub_ops
6. exceptions
7. analytics
8. auth/admin

Each module should have:
- models
- services
- routes or blueprint handlers
- templates where relevant
- validation logic
- tests later

---

## Initial Architecture
Use a Flask modular monolith.

Suggested structure:

```text
app/
  __init__.py
  extensions.py
  config.py

  common/
    enums.py
    utils.py
    validators.py
    audit.py

  auth/
    routes.py
    services.py
    templates/

  network/
    routes.py
    services.py
    models.py
    templates/

  planning/
    routes.py
    services.py
    models.py
    templates/

  dispatch/
    routes.py
    services.py
    models.py
    templates/

  monitoring/
    routes.py
    services.py
    models.py
    templates/

  hub_ops/
    routes.py
    services.py
    models.py
    templates/

  exceptions/
    routes.py
    services.py
    models.py
    templates/

  analytics/
    routes.py
    services.py
    models.py
    templates/

templates/
static/
tests/
run.py
```

MongoDB collections should be separated clearly by domain concerns.

---

## Data Modeling Principles
The database is MongoDB, but the model should still be disciplined.

### Key modeling principles
- Separate master data from operational data
- Separate planning from execution
- Preserve traceability from shipment -> load unit -> trip -> facility events
- Keep exception handling first-class
- Avoid giant documents that become hard to update safely
- Use references when objects are operationally independent
- Duplicate only where it simplifies reads meaningfully
- Always store timestamps clearly
- Keep audit trails for critical changes

---

## Main Business Objects

### Master Data
- Facility
- FacilityCapacityProfile
- Lane
- LaneScheduleTemplate
- ServiceClass
- VehicleType
- Asset
- Carrier
- OperationalThreshold

### Planning / Operations
- PlanningCycle
- TripPlan
- DispatchWave
- Trip
- TripStop
- LoadUnit
- Shipment
- ShipmentMovement
- Dock
- DockAssignment

### Monitoring / Risk
- TripPosition
- TripEtaSnapshot
- FacilityCapacitySnapshot

### Exceptions
- ExceptionCase
- RecoveryOption
- RecoveryAction

### Audit / Events
- DomainEvent
- AuditLog

---

## MongoDB Collection Guidance
Use collections such as:

- facilities
- facility_capacity_profiles
- lanes
- lane_schedule_templates
- service_classes
- vehicle_types
- assets
- carriers
- operational_thresholds
- planning_cycles
- trip_plans
- dispatch_waves
- trips
- trip_stops
- load_units
- shipments
- shipment_movements
- docks
- dock_assignments
- trip_positions
- trip_eta_snapshots
- facility_capacity_snapshots
- exception_cases
- recovery_options
- recovery_actions
- domain_events
- audit_logs
- users

Keep `_id` as ObjectId unless there is a very good reason not to.

Also keep business identifiers such as:
- `facilityCode`
- `laneCode`
- `tripCode`
- `caseCode`
- `shipmentNo`
- `loadUnitCode`

These should be unique where appropriate.

---

## Important Enumerations

### FacilityType
- HUB
- DEPOT
- GATEWAY
- YARD
- LOCKER_NODE
- PARTNER_NODE

### LaneType
- LINEHAUL
- FEEDER
- TRANSFER
- INTERNATIONAL_INJECTION
- REVERSE

### TripStatus
- PLANNED
- ASSIGNED
- LOADING
- LOADED
- READY_TO_DISPATCH
- DISPATCHED
- IN_TRANSIT
- ARRIVED
- AWAITING_DOCK
- UNLOADING
- COMPLETED
- CANCELLED
- EXCEPTION

### LiveExecutionStatus
- ON_SCHEDULE
- MINOR_RISK
- AT_RISK
- SEVERELY_DELAYED
- OFF_ROUTE
- STOPPED_UNEXPECTEDLY
- RECOVERY_IN_PROGRESS

### ExceptionCaseType
- UNDERFILL
- CONNECTION_RISK
- DISCREPANCY
- VEHICLE_BREAKDOWN
- OFF_ROUTE
- UNEXPECTED_STOP
- ORIGIN_OVERLOAD
- DESTINATION_OVERLOAD
- MORNING_RELEASE_RISK

---

## Core State Rules

### Trip lifecycle
A trip should follow an explicit lifecycle:

- PLANNED
- ASSIGNED
- LOADING
- LOADED
- READY_TO_DISPATCH
- DISPATCHED
- IN_TRANSIT
- ARRIVED
- AWAITING_DOCK
- UNLOADING
- COMPLETED

Possible exception branches:
- CANCELLED
- EXCEPTION

Every state transition must be validated in service logic.
Do not change status directly in routes without validation.

### Load unit lifecycle
- CREATED
- ALLOCATED_TO_TRIP
- LOADED
- IN_TRANSIT
- ARRIVED_AT_FACILITY
- UNLOADED
- RELEASED_TO_NEXT_PROCESS

### Exception case lifecycle
- OPEN
- ANALYZING
- RECOMMENDATION_READY
- APPROVED
- IN_PROGRESS
- RESOLVED
- EXPIRED
- ESCALATED
- CANCELLED

---

## UI Principles
This application is for operations people.

Therefore:
- clarity beats beauty
- data density is acceptable
- tables are important
- timelines are important
- color coding should be simple and functional
- avoid excessive animation
- use Bootstrap components consistently
- screens should be easy to operate during busy periods

Preferred screen patterns:
- dashboard cards
- filterable tables
- trip detail pages
- exception detail pages
- wave planning boards
- status badges
- timeline/event history sections

---

## Initial Screen Set

### Network
- Facilities list
- Facility detail
- Lanes list
- Lane detail

### Planning
- Nightly lane planning board
- Trip plan review page
- Dispatch wave page

### Dispatch
- Dispatch board
- Trip detail page
- Ready-to-dispatch queue

### Monitoring
- Live trip monitoring page
- At-risk trips page
- ETA risk board

### Hub Ops
- Inbound board
- Outbound board
- Dock assignment page
- Arrival/unload reconciliation page

### Exceptions
- Open exception list
- Exception detail page
- Recovery action page
- Underfill decision page
- Connection risk page

### Analytics
- Lane KPI page
- Facility KPI page

---

## First Build Sequence
Implement in the following order.

### Phase 1
Foundation:
- Flask project structure
- config
- MongoDB integration
- auth skeleton
- shared enums
- base utilities
- audit logging helper

### Phase 2
Master data:
- facilities
- lanes
- service classes
- vehicle types
- assets

### Phase 3
Planning:
- planning cycle
- trip plan
- dispatch wave
- nightly planning screen

### Phase 4
Execution:
- trip
- load unit
- dispatch board
- trip state transitions

### Phase 5
Monitoring:
- trip positions
- ETA snapshots
- at-risk status logic

### Phase 6
Hub ops and exceptions:
- arrival/unload
- discrepancy handling
- connection risk
- underfill
- overload

### Phase 7
Analytics and hardening:
- KPI pages
- better validation
- test coverage
- permissions
- audit improvement

---

## Coding Approach for Copilot
Copilot should not be asked to build everything at once.
Instead, it should work in bounded tasks.

Good task examples:
- create Flask blueprint for facilities
- implement facility CRUD with MongoDB
- add Bootstrap templates for facilities list and detail
- create trip model helper and service methods
- implement trip lifecycle validation methods
- create dispatch board template
- implement exception case creation and listing
- add audit log insertion helper

Bad task examples:
- build the whole system
- design everything yourself
- invent fields freely
- mix all modules together

---

## Quality Rules
- No magic field names scattered around the codebase
- Centralize enums and repeated constants
- Services handle business logic
- Routes stay thin
- Templates should be simple and readable
- Every critical write operation should optionally log audit records
- Use consistent naming across model, service, and template layers
- Keep functions reasonably small
- Prefer explicit code over clever code

---

## Naming Conventions
Use English in code and database fields.

Examples:
- `facilityCode`
- `plannedDepartureAt`
- `actualArrivalAt`
- `liveExecutionStatus`
- `exceptionCaseType`

Avoid Turkish field names in code and data schema.

UI text can later be Turkish-first if needed, but code and schema stay English.

---

## What Not To Build Yet
Do not build these in the first version:
- microservices
- Redis
- WebSocket infrastructure unless necessary later
- complex optimization engine
- ML-based ETA prediction
- route engine integration
- subcontractor settlement automation
- digital twin
- advanced simulation
- heavy map features

Keep the first version operational and simple.

---

## First Technical Target
The first usable version should let a user:
- manage facilities and lanes
- create a nightly planning cycle
- generate and edit trip plans
- convert trip plans into trips
- dispatch trips
- update trip statuses
- record arrivals
- open exception cases
- view at-risk trips
- inspect audit history for important actions

If that works, the platform has a real backbone.

---

## Suggested First Task for Copilot
Start by creating the Flask project skeleton with:
- application factory
- config structure
- MongoDB connection helper
- base blueprint registration
- Bootstrap base layout
- auth placeholder
- a home/dashboard page
- common enums and audit helper
- folders for all major modules

Then move to master data modules.
