"""
movulift.core.routes: the route table, text length limits and enum word tables of the Movu service API.

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default.
Design: DS-IGN-03 section 2 (core.routes, tables only) and D6; Set A docs/interface/reference/routes/*.md and
spec v10 (movu-lift-v1 10.json) at MovuHandoff pin 6bf2802; Set B how-to/routes/index.md (priorities).
Used by: movulift.core.body, movulift.core.replies, movulift.runtime.requests, movulift.runtime.worker,
         movulift.core.legs, movulift.core.status, movulift.core.poll, movulift.core.loadmoved.
Tags read/written: none (pure logic, tables only: no function in this module does any work).

Every row carries a cite comment. Change a route, a limit or a word here and nowhere else.
"""

# Base path of every route (spec v10 paths; Set A routes/index.md).
API_BASE_PATH = "/movu-api/lift/v1/"

# Request priorities, lowest number first (Set B tag-and-data-model Movu_Request.Priority; DS-03:27).
PRIORITY_CHECKPOINT = 1  # mission-validation, lift-moved, mission-result (Set A arbitration order)
PRIORITY_DIRECTION = 1  # position-state-changed: Set B design choice, same class as a checkpoint
PRIORITY_LOAD_MOVED = 1  # lift-load-moved: Set B design choice, same class as a checkpoint
PRIORITY_HEARTBEAT = 2  # lift-status-update
PRIORITY_HEALTH = 3  # health
PRIORITY_GRANT = 4  # lift-pickup, lift-delivery (grant poll)
PRIORITY_POLL = 5  # position-status (status poll)

# route_key -> method, path, priority, is_poll, how a 422 reply looks.
#   is_poll: a poll is never retried (Set B retry-and-backoff rule "Polls": grant polls and status polls; the worker
#            tests Priority in (4, 5)).
#   unprocessable: "object" = PlcUnprocessableDetails {reason, message}; "string" = a bare JSON string;
#            "none" = the spec declares no 422 for the route (spec v10 responses of each path).
# lift-state-changed is never sent by the MVP (DS-IGN-03 D12), so it has no row.
ROUTES = {
    # spec v10 POST /movu-api/lift/v1/lift-pickup; LiftLoadRequest in, LiftMission out; 422 PlcUnprocessableDetails
    "lift-pickup": {
        "method": "POST", "path": API_BASE_PATH + "lift-pickup",
        "priority": PRIORITY_GRANT, "is_poll": True, "unprocessable": "object",
    },
    # spec v10 POST .../lift-delivery; same schemas as lift-pickup
    "lift-delivery": {
        "method": "POST", "path": API_BASE_PATH + "lift-delivery",
        "priority": PRIORITY_GRANT, "is_poll": True, "unprocessable": "object",
    },
    # spec v10 POST .../mission-validation; LiftCheckpointResult in, 200 no body; 422 bare string
    "mission-validation": {
        "method": "POST", "path": API_BASE_PATH + "mission-validation",
        "priority": PRIORITY_CHECKPOINT, "is_poll": False, "unprocessable": "string",
    },
    # spec v10 POST .../lift-moved; LiftCheckpointResult in; 422 bare string
    "lift-moved": {
        "method": "POST", "path": API_BASE_PATH + "lift-moved",
        "priority": PRIORITY_CHECKPOINT, "is_poll": False, "unprocessable": "string",
    },
    # spec v10 POST .../mission-result; LiftCheckpointResult in; 422 bare string
    "mission-result": {
        "method": "POST", "path": API_BASE_PATH + "mission-result",
        "priority": PRIORITY_CHECKPOINT, "is_poll": False, "unprocessable": "string",
    },
    # spec v10 POST .../lift-status-update (the heartbeat); LiftStatusDetails in; 422 bare string
    "lift-status-update": {
        "method": "POST", "path": API_BASE_PATH + "lift-status-update",
        "priority": PRIORITY_HEARTBEAT, "is_poll": False, "unprocessable": "string",
    },
    # spec v10 GET .../health; no body; MovuHealth out; no 422 declared
    "health": {
        "method": "GET", "path": API_BASE_PATH + "health",
        "priority": PRIORITY_HEALTH, "is_poll": False, "unprocessable": "none",
    },
    # spec v10 POST .../position-status; PositionStatusDetails in, MovuPositionDetails out; 422 bare string
    "position-status": {
        "method": "POST", "path": API_BASE_PATH + "position-status",
        "priority": PRIORITY_POLL, "is_poll": True, "unprocessable": "string",
    },
    # spec v10 POST .../position-state-changed; PositionStateDetails in; 422 PlcUnprocessableDetails
    "position-state-changed": {
        "method": "POST", "path": API_BASE_PATH + "position-state-changed",
        "priority": PRIORITY_DIRECTION, "is_poll": False, "unprocessable": "object",
    },
    # spec v10 POST .../lift-load-moved; LiftLoadMovedRequest in; 422 PlcUnprocessableDetails
    "lift-load-moved": {
        "method": "POST", "path": API_BASE_PATH + "lift-load-moved",
        "priority": PRIORITY_LOAD_MOVED, "is_poll": False, "unprocessable": "object",
    },
}

# Text length limits, in characters. A text over its limit is refused, never cut (CODING_STANDARD section 5).
LIMITS = {
    # Lift identifier = ZONE(3) AREA(3) KIND "LFT"(3) LIFTID(3) (Set A positions.md section 1; DS-13:21)
    "lift_identifier": 12,
    # Longest position name: storage location 21 characters (positions.md section 1; lift-load-moved card: up to 21)
    "position_name": 21,
    # Mission destination and intendedDelivery are received up to 64 characters, so that a too-long one can be
    # rejected (positions.md section 3, DS-14:25); the same bound for a position echoed in a checkpoint
    "mission_text": 64,
    # Barcode: up to 64 characters (lift-delivery, lift-load-moved, position-status cards)
    "barcode": 64,
    # Checkpoint error message: at most 128 characters (mission-validation card, errorDetails[0].message)
    "checkpoint_message": 128,
    # lift-status-update and position-state-changed messages: STR0128 in the PLC build (BuildStatus.st,
    # BuildPositionState.st)
    "status_message": 128,
    # position-status message: STR0064 in the PLC build (PosStatusBuild.st)
    "position_status_message": 64,
    # lift-load-moved reason text: up to 32 characters (Set B lift-load-moved, IG:199)
    "load_moved_reason": 32,
    # 422 PlcUnprocessableDetails.message: up to 256 characters, the PLC cell size (lift-pickup card, SEQ:248)
    "unprocessable_message": 256,
    # Health reply: bounded list. Set B design bound; the PLC build did not read the body (health card).
    "health_check_count": 32,
    "health_check_name": 64,
}

# LiftIN.LiftStatus (machine coding) -> LiftStatus enum word of spec v10. Idle is sent as Stopped
# (user ruling 2026-10-22, BuildStatus.st; Set B lift-status-update).
STATUS_TEXT = {
    1: "Stopped",
    2: "Running",
    3: "Faulted",
}

# The words spec v10 allows (LiftStatus enum), for builders that already hold text.
LIFT_STATUS_WORDS = ("Running", "Stopped", "Faulted")

# PositionStatus enum of spec v10 and the machine coding (PollEntry.Status, PosStatusBuild.st).
POSITION_STATUS_TEXT = {
    1: "Empty",
    2: "Occupied",
    3: "Faulted",
    4: "Mismatch",
}
POSITION_STATUS_WORDS = ("Empty", "Occupied", "Faulted", "Mismatch")

# PositionDirection enum of spec v10 and the machine coding (UDT_Movu_PosDir: 1 Inbound, 2 Outbound).
DIRECTION_TEXT = {
    1: "Inbound",
    2: "Outbound",
}

# LiftHandlingType enum of spec v10 -> machine coding (UDT_Movu_LiftOUT.HandlingType: 1, 2, 3).
HANDLING_TYPE_CODE = {
    "Pallet": 1,
    "Shuttle": 2,
    "LoadedShuttle": 3,
}

# PlcUnprocessableReasonType enum of spec v10 -> machine coding (UDT_Movu_LiftOUT.LastReason: 1 Fault, 2 Hold).
UNPROCESSABLE_REASON_CODE = {
    "Fault": 1,
    "Hold": 2,
}

# MovuHealthStatus enum of spec v10.
HEALTH_STATUS_WORDS = ("Unhealthy", "Degraded", "Healthy")

# LiftResult enum of spec v10 (checkpoint result).
RESULT_SUCCESS = "Success"
RESULT_FAILURE = "Failure"
