"""
movulift.core.codes: constant tables for reply classes, error codes and event kinds.

Target: Ignition 8.3 (bench 8.3.11), gateway scope, Jython 2.7. Project Movu, tag provider default.
Design: DS-IGN-03 section 2 (core.codes) and D6; Set B how-to/classify-replies-from-a-table.md (17 rows),
post-events-and-keep-a-journal.md (post-sites table); MovuLift src/aoi/error_map.json and event_catalog.json (pin 6bf2802).
Used by: movulift.core.classify, movulift.core.events, movulift.core.severity.
Tags read/written: none (pure logic, data only).

This module holds data only: nothing runs at module level except building literals.
"""

# ---------------------------------------------------------------------------------------------------------------------
# CLASS_ROWS: the 17-row classify table. First matching row wins, rows are ordered most specific first.
# Source: Set B how-to/classify-replies-from-a-table.md "The rows" (JSON block, lines 62-80).
# Row layout (a tuple, read by position through the ROW_* index constants below):
#   (name, kind, transport, status_low, status_high, class_id, retry, unknown, code)
#   kind      : "truncated" | "parse" | "transport" | "status"
#   transport : for kind "transport" the send outcome to match; for kind "status" always "none" (a reply arrived);
#               None for "truncated" and "parse" rows.
#   status_low, status_high : inclusive HTTP status range for "status" rows; None = unbounded on that side.
#   retry / unknown : 1 or 0.   code : 9060-9068 code of the class, 0 for success.
# ---------------------------------------------------------------------------------------------------------------------
ROW_NAME = 0
ROW_KIND = 1
ROW_TRANSPORT = 2
ROW_STATUS_LOW = 3
ROW_STATUS_HIGH = 4
ROW_CLASS = 5
ROW_RETRY = 6
ROW_UNKNOWN = 7
ROW_CODE = 8

CLASS_ROWS = (
	# reply longer than the reply cap: checked first [ERR:7]
	("TRUNC", "truncated", None, None, None, 10, 0, 0, 9068),
	# reply could not be parsed [ERR:8]
	("PARSE", "parse", None, None, None, 9, 0, 0, 9067),
	# library style "no response"; here a send exception mapped to no response [ERR:9] [ERR:49]
	("NORESP_LIB", "transport", "no_response", None, None, 8, 1, 0, 9060),
	# call watchdog expired: class 8 forced, code stays 9061 [DS-03:156] [ERR:50]
	("NORESP_WD", "transport", "watchdog", None, None, 8, 1, 0, 9061),
	# a send exception not yet mapped: transport error, class 6, journal its type [ERR:10-19] [ERR:50]
	("EXCEPTION", "transport", "exception", None, None, 6, 0, 1, 9061),
	# success [ERR:20]
	("OK2XX", "status", "none", 200, 299, 1, 0, 0, 0),
	# redirect: configuration error [ERR:21]
	("REDIR3XX", "status", "none", 300, 399, 7, 0, 0, 9062),
	# our payload is wrong [ERR:22]
	("HTTP400", "status", "none", 400, 400, 3, 0, 0, 9065),
	# not found [ERR:23]
	("HTTP404", "status", "none", 404, 404, 4, 0, 0, 9066),
	# unprocessable: the caller decides [ERR:24]
	("HTTP422", "status", "none", 422, 422, 2, 0, 0, 9064),
	# any other 4xx: generic row, Unknown flag [ERR:25]
	("HTTP4XX", "status", "none", 400, 499, 3, 0, 1, 9065),
	# server error [ERR:26]
	("HTTP500", "status", "none", 500, 500, 5, 1, 0, 9063),
	# service unavailable [ERR:27]
	("HTTP503", "status", "none", 503, 503, 5, 1, 0, 9063),
	# any other 5xx: generic row, Unknown flag [ERR:28]
	("HTTP5XX", "status", "none", 500, 599, 5, 1, 1, 9063),
	# negative status [ERR:29]
	("STATNEG", "status", "none", None, -1, 6, 0, 1, 9061),
	# no status and no failure: no result [ERR:34]
	("NORESULT", "status", "none", 0, 0, 6, 0, 0, 9061),
	# 1xx, 600 and above [ERR:30]
	("STATOTHER", "status", "none", 1, None, 6, 0, 1, 9061),
)

# ---------------------------------------------------------------------------------------------------------------------
# CLASS_INFO: class id -> (name, link severity the class causes).
# Link severity: 2 = the channel goes Failing (classes 5 and 8, retried), 0 = no link effect.
# A heartbeat caps the effect at Warning (1): that cap is applied by the worker, not here (DS-03:113).
# Source: Set A errors.md class table (lines 40-51) and Set B classify page step 5 (lines 111-116).
# ---------------------------------------------------------------------------------------------------------------------
CLASS_INFO = {
	1: ("OK", 0),
	2: ("Unprocessable", 0),
	3: ("Client error", 0),
	4: ("Not found", 0),
	5: ("Server error", 2),
	6: ("Transport library error", 0),
	7: ("Redirect", 0),
	8: ("No response", 2),
	9: ("Parse error", 0),
	10: ("Truncated", 0),
	11: ("Cancelled", 0),
	12: ("Requester fault", 0),
}

# Source: MovuLift src/aoi/error_map.json (86 entries, codes 9000-9399; text shortened to the first clause, name kept).
ERROR_CODES = {
	9010: 'KIND: no configured KIND code found at its distance from the end',
	9011: 'LEN3: length: a configured code or lift ID',
	9012: 'RANGE: number out of range',
	9013: 'TEXT: retired',
	9014: 'DIGIT: non-digit in the digit part behind a matching KIND code',
	9015: 'ROOM: destination too small',
	9016: 'IDENT: identity: zone, area or lift ID is not this one',
	9017: 'CHAR: character: lower case or non-alphanumeric in ZONE, AREA, KIND or LIFTID',
	9019: 'TALUS: any other TALUS code',
	9020: 'EVTARG: invalid event severity',
	9021: 'EVTRING: event ring state corrupt: index or count out of range',
	9030: 'NOSTATUS: position status not reportable: PollEntry.Status not 1..4',
	9031: 'BODYBUILD: request body build failed',
	9032: 'REPLYPARSE: reply parse failed',
	9033: 'REPLYMISSING: reply field missing',
	9034: 'REPLYINVALID: reply field invalid',
	9040: 'LCALL: invalid call selector: Inp_Call not one of the calls of the lift AOI',
	9041: 'LBODYBUILD: lift request body build failed',
	9042: 'LINPUT: required input empty or invalid: lift identifier empty, delivery barcode empty, position empty on a Success checkpoint, errorCode not above 0 on a Fai',
	9043: 'LSTATUS: lift status not reportable: Inp_Status not 1..3',
	9044: 'LREPLYPARSE: lift reply parse failed',
	9045: 'LREPLYMISSING: lift reply field missing',
	9046: 'LREPLYINVALID: lift reply field invalid',
	9047: 'LHANDLING: handlingType not Pallet, Shuttle or LoadedShuttle',
	9048: 'UREPLYPARSE: 422 reply',
	9049: 'UREPLYMISSING: 422 reply reason missing',
	9050: 'UREPLYINVALID: 422 reply field invalid: FindKey ER 5104',
	9051: 'UREASON: 422 reply reason not Fault or Hold',
	9052: 'SEQTIMEOUT: mission sequence: a lift wait step timed out',
	9053: 'LIFTFAIL: mission sequence: the lift reported a Failure at a checkpoint',
	9054: 'SEQABORT: mission sequence: operator abort of a mission',
	9055: 'COMMHOLD: mission sequence: comm hold, the service link was not OK during a mission',
	9056: 'VALLIMIT: mission sequence: the validation failure limit was reached',
	9057: 'LMINPUT: BuildLoadMoved input invalid: barcode or lift identifier empty or its LEN above the SIZE of its DATA, or reason text not fitting STR0032',
	9058: 'PSINPUT: BuildPositionState input invalid: position empty or its LEN above the SIZE of its DATA, or direction not 1 Inbound or 2 Outbound',
	9059: 'DIRREFUSED: direction sequence: a request refused',
	9060: 'COMM: transport: comm error, no response',
	9061: 'RACERR: transport: other raC error or no result at all',
	9062: 'REDIRECT: transport: redirect, HTTP 3xx or raC 4003',
	9063: 'HTTP5XX: transport: server error HTTP 5xx',
	9064: 'HTTP422: transport: unexpected HTTP 422',
	9065: 'HTTP4XX: transport: other HTTP 4xx, 400 family, not 404/422',
	9066: 'HTTP404: transport: not found HTTP 404',
	9067: 'PARSE: transport: parse error of the response',
	9068: 'TRUNC: transport: response body truncated, did not fit UDT_Movu_Req.Response',
	9072: 'DIRSVCFAULT: position-state-changed send refused',
	9073: 'ZDESTNOTEMPTY: mission refused: destination position not empty or pallet present',
	9074: 'ZSRCNOTREADY: mission refused: source position not Ready',
	9075: 'ZLINKDOWN: mission refused: Zone interface not alive',
	9076: 'ZNOMODE: mission refused: the mission position has no valid mode',
	9077: 'ZMODEEQUAL: mission refused: wrong direction for the leg and the position cannot change',
	9079: "ZINTDIFF: mission refused: a delivery mission's intended delivery position differs from its destination position",
	9080: 'URLLEN: URL build: a .LEN invalid, below 0 or above the size of its .DATA',
	9081: 'URLSCHEME: URL build: scheme invalid',
	9082: 'URLHOST: URL build: host invalid: empty, a space or control byte, a byte 0x7F or above, or one of / ? # @ : [ ]',
	9083: 'URLPORT: URL build: port outside 0..65535',
	9084: 'URLPATH: URL build: path invalid',
	9085: 'URLROOM: URL build: the URL does not fit the destination',
	9089: 'URLTALUS: URL build: any other TALUS code from func_Str_UrlBuild',
	9090: 'LNOTAUTO: mission refused: the lift is not in auto mode',
	9091: 'LESTOP: mission refused: the lift emergency stop is pulled',
	9092: 'LALARM: mission refused: a lift alarm is active',
	9093: 'LFAULTED: mission refused: the lift reported Faulted',
	9094: 'DIRVALREFUSED: mission validation: the service refused the automatic direction change',
	9095: 'DIRNEEDSACK: mission validation: the direction change needs a CNV or AOR acknowledgement',
	9096: 'DIROPREFUSED: operator direction change: position-state-changed answered with a non-200 other than 422 Hold',
	9097: 'DIRBUSY: position busy: a direction change, restore or request is pending on the position or its group',
	9098: 'SAMESLOT: mission refused: intended delivery position equals the pickup position',
	9101: 'VPARSED: mission validation: response parsed',
	9102: 'VMISSIONID: mission validation: missionId not an integer above 0 within int64',
	9103: 'VTRACKID: RETIRED',
	9104: 'VTRACKECHO: RETIRED',
	9105: 'VDEST: mission validation: destination empty',
	9106: 'VTRUNC: mission validation: a mission text was truncated',
	9107: 'VHANDLING: mission validation: handlingType not 1, 2 or 3',
	9108: 'VINTENDED: mission validation: intendedDelivery readable',
	9109: 'VMISSIONFIT: mission validation: missionId text does not fit its field',
	9110: 'VEXTRA: mission validation: unknown extra fields',
	9120: 'VDKIND: mission validation: destination not a valid position name of this lift, decode KIND',
	9121: 'VDLEN: mission validation: destination not a valid position name of this lift, decode LEN3',
	9122: 'VDRANGE: mission validation: destination not a valid position name of this lift, decode RANGE',
	9124: 'VDDIGIT: mission validation: destination not a valid position name of this lift, decode DIGIT',
	9125: 'VDROOM: mission validation: destination not a valid position name of this lift, decode ROOM',
	9126: 'VDIDENT: mission validation: destination not a valid position name of this lift, decode IDENT',
	9127: 'VDCHAR: mission validation: destination not a valid position name of this lift, decode CHAR',
	9129: 'VDTALUS: mission validation: destination not a valid position name of this lift, decode TALUS',
}

# Source: MovuLift src/aoi/event_catalog.json (33 kinds). Value = (kind id, severity, meaning text).
# Severity 1 Error, 2 Warning, 3 Info, 4 Trace (Set B post-events page, post-sites table). The catalog has no severity;
# kinds 9, 10, 11 are 'not specified' there and are set to Info (3) here: ARCHITECT-REVIEW (no post site exists for them).
EVENT_KINDS = {
	'mission.started': (1, 3, 'a mission was taken on'),
	'validation.ok': (2, 3, 'mission validation passed'),
	'validation.failed': (3, 2, 'mission validation failed'),
	'checkpoint.ok': (4, 3, 'a checkpoint report was accepted'),
	'checkpoint.failed': (5, 1, 'a checkpoint report failed'),
	'mission.done': (6, 3, 'the mission ended normally'),
	'error.entered': (7, 1, 'a sequence entered its error step'),
	'abort': (8, 2, 'abort'),
	'reset': (9, 3, 'reset'),
	'manual.entered': (10, 3, 'manual mode entered'),
	'manual.exited': (11, 3, 'manual mode left'),
	'comm.warning': (12, 2, 'channel severity rose to warning'),
	'comm.error': (13, 1, 'channel severity rose to error'),
	'comm.cleared': (14, 3, 'channel severity cleared'),
	'request.retry': (15, 2, 'a request is retried'),
	'poll.grant': (16, 4, 'a poll entry was granted the channel'),
	'poll.late': (17, 2, 'a poll ran later than its interval'),
	'config.alarm': (18, 1, 'a configuration alarm'),
	'position.status.changed': (19, 3, 'a position status changed'),
	'request.failed': (20, 1, 'a request completed with Error by a non-retried class or an abandoned call'),
	'requester.timeout': (21, 1, 'a granted requester did not set Ready within GrantWatchdogMs'),
	'request.done': (22, 4, 'a request completed successfully'),
	'load.moved.sent': (23, 3, 'a lift-load-moved report completed'),
	'position.state.sent': (24, 3, 'a position-state-changed call completed'),
	'dir.change.requested': (25, 3, 'a direction change was requested'),
	'dir.change.service.done': (26, 3, 'the service acknowledged the drain of a direction change'),
	'dir.change.acked': (27, 3, 'every required party acknowledged a direction change'),
	'dir.change.failed': (28, 2, 'a direction change failed'),
	'barcode.mismatch': (29, 2, 'the service barcode differs from the PLC barcode in Ready'),
	'zone.data.unknown': (30, 2, 'UnknownPallet or OrphanData fault'),
	'zone.link.invalid': (31, 2, 'the Zone Movu interface is not alive'),
	'mission.refused': (32, 2, 'a mission was refused by the Zone guards 9073-9075'),
	'raC.minorfault': (33, 2, 'the raC Client call window raised a minor fault recorded by Program MovuCore'),
}