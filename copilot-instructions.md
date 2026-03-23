# Copilot Instructions for Middle Mile Platform

## Purpose
You are assisting in the implementation of a **middle-mile operations platform** for a large parcel carrier.

Your job is to generate code that follows the design constraints in `context.md`.

You must prioritize:
- correctness
- simplicity
- modularity
- explicit business logic
- maintainability

Do not invent a radically different architecture.

---

## Mandatory Technical Constraints
- Use **Python + Flask**
- Use **MongoDB**
- Use **Flask templates + HTML + Bootstrap 5**
- Keep the system a **modular monolith**
- Do **not** introduce microservices
- Do **not** introduce Redis
- Do **not** introduce React, Vue, Angular, or similar frontend frameworks
- Do **not** add Celery unless explicitly requested later
- Prefer simple synchronous flows first

---

## Architectural Rules
- Use Flask blueprints by module
- Use an application factory pattern
- Keep business logic in service layers
- Keep route handlers thin
- Keep templates in module-specific folders where appropriate
- Keep shared enums, validators, and audit logic in a common module
- MongoDB access should be organized and consistent
- Use explicit validation for status transitions

---

## Domain Rules You Must Respect
Main modules:
- network
- planning
- dispatch
- monitoring
- hub_ops
- exceptions
- analytics
- auth/admin

Core business objects include:
- Facility
- Lane
- PlanningCycle
- TripPlan
- DispatchWave
- Trip
- LoadUnit
- Shipment
- ShipmentMovement
- Dock
- DockAssignment
- ExceptionCase
- RecoveryOption
- RecoveryAction
- AuditLog

Do not collapse unrelated concepts into one oversized document or one oversized service.

---

## Database Guidance
Use MongoDB collections with disciplined structure.

Prefer:
- one collection per major aggregate or operational concept
- references between operationally separate objects
- embedded subdocuments only when they are tightly owned and always used together

Examples:
- `trips` separate from `load_units`
- `shipments` separate from `shipment_movements`
- `exception_cases` separate from `recovery_actions`
- `audit_logs` separate from business collections

Always keep:
- `_id`
- created/updated timestamps where relevant
- business identifiers where needed, such as `tripCode`

---

## Coding Style
- Use clear English naming
- Keep functions and methods focused
- Avoid overengineering
- Avoid generic abstractions with no immediate need
- Avoid very deep inheritance
- Prefer explicit code
- Prefer readable service methods
- Use helper functions for repeated patterns
- Write comments only where they add real value

---

## UI Guidance
This is an internal operations platform.

UI should be:
- practical
- table-oriented
- dense but readable
- Bootstrap-based
- easy to scan quickly

Use:
- tables
- cards
- badges
- filters
- timelines
- simple forms
- standard Bootstrap layout

Do not spend time on fancy effects.

---

## State Management Rules
Do not allow direct arbitrary state changes.

### Trip states
Allowed states:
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

Implement trip transition validation in service logic.

### Exception states
Allowed states:
- OPEN
- ANALYZING
- RECOMMENDATION_READY
- APPROVED
- IN_PROGRESS
- RESOLVED
- EXPIRED
- ESCALATED
- CANCELLED

### Live execution statuses
- ON_SCHEDULE
- MINOR_RISK
- AT_RISK
- SEVERELY_DELAYED
- OFF_ROUTE
- STOPPED_UNEXPECTEDLY
- RECOVERY_IN_PROGRESS

---

## Audit Requirements
Critical operations should support audit logging.

Examples:
- facility created or updated
- lane created or updated
- trip plan approved
- trip dispatched
- trip arrival registered
- exception case opened or resolved
- recovery action approved

Audit logs should be easy to query and understand.

---

## First Priorities
Build in this order unless instructed otherwise:

1. Flask project skeleton
2. Shared modules: config, enums, audit, Mongo helpers
3. Auth placeholder and base layout
4. Facilities module
5. Lanes module
6. Planning cycles and trip plans
7. Dispatch waves
8. Trips and trip state lifecycle
9. Dispatch board
10. Trip detail page
11. Exception list and detail pages

Do not jump ahead to advanced analytics or optimization.

---

## How to Respond to Tasks
When given a task:
1. Stay within the requested scope
2. Reuse existing project patterns
3. Do not rename unrelated structures
4. Do not perform broad refactors unless asked
5. Include minimal necessary code only
6. Keep the code consistent with previous modules

---

## When Creating Files
Prefer structures like:

```text
app/network/routes.py
app/network/services.py
app/network/models.py
app/network/templates/network/facilities_list.html
app/network/templates/network/facility_form.html
```

Similarly for other modules.

---

## When Writing MongoDB Code
- Keep collection names explicit
- Use helper functions or repository-style wrappers only if they stay simple
- Normalize date handling
- Validate required fields before writes
- Keep indexes in a dedicated setup/init area or documented clearly

---

## When Writing Flask Routes
- Keep routes thin
- Call service functions
- Validate request data
- Return templates for HTML pages
- Use redirects and flash messages appropriately for form actions
- Avoid business logic inside route functions

---

## When Writing Templates
- Extend a shared base template
- Use Bootstrap 5 classes
- Use reusable partials where helpful but do not over-partialize
- Show validation and flash messages clearly
- Keep status badges consistent
- Prefer clean tables for operational views

---

## Initial Deliverable Definition
The first meaningful product increment should allow:
- facility management
- lane management
- planning cycle creation
- trip plan creation and review
- dispatch wave creation
- trip creation from trip plan
- trip status transitions
- dispatch confirmation
- arrival confirmation
- exception case creation and listing

That is enough to form a usable operational backbone.

---

## Things You Must Avoid
- introducing a frontend SPA
- inventing a new stack
- adding message brokers early
- adding optimization engines too early
- building map-heavy features first
- building a full generic framework before actual business features
- burying domain rules inside templates

---

## Safe Assumptions
Unless told otherwise:
- timezone-aware timestamps are preferred
- code and schema are in English
- UI can stay simple
- tests can be added after the core structure is stable
- Bootstrap 5 is the styling base
- server-rendered pages are preferred over client-heavy architecture

---

## First Task You Should Execute
Create the project skeleton and common infrastructure for a Flask modular monolith with MongoDB and Bootstrap templates, ready for the Facilities module to be implemented next.
