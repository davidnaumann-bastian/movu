# Studio 5000 conveyor-to-lift mock

The controller at `192.168.254.1` is a FactoryTalk Logix Echo `Emulate 5590`
controller running the `MPA_210KF1_2` v38 project. The relevant live program is
`MainTask > Lift1`.

## Install

1. Keep the emulator offline from physical equipment.
2. In Logix Designer v38, import `Movu_ConveyorToLift_Mock.L5X` into the
   existing `Lift1` program.
3. Add one conditionally scanned JSR as the **last rung of `_LiftMain`**:

   ```text
   [XIC(Mock_Enable), XIC(Mock_Reset)] JSR _155_Movu_ConveyorToLift_Mock
   ```

   The mock must run after `_010_MapLiftIN` and every movement/mission routine,
   otherwise the normal mapping overwrites the simulated LiftIN handshake bits.

4. Verify the routine and finalize the online edit.

The JSR removes the "routine cannot be reached by the main routine" warning.

The import contains a Ladder Diagram routine. The neutral-text rung reference
is in `Movu_ConveyorToLift_Mock.rll.txt`.

## Run

1. Set `Mock_TimeoutScans` if the existing default of `20000` scans is not
   suitable.
2. Set `Mock_Enable`.
3. Pulse `Mock_Start`.
4. The mock pulses the existing
   `Lift1Conveyor_ZoneIO.IN.HMI_B_ManualAddPallet` command.
5. The mock observes `Movu_IL1_LiftOUT.Phase` and simulates the pickup
   handshakes:
   - Phase `1`: `MovedToPosition_Req`
   - Phase `2`: `LoadReceived_Req` and pallet deletion
   -    After the receive hold: `MissionDone_Req`
6. The mock stays active for delivery:
   - Phase `1`: `MovedToPosition_Req`
   - Phase `3`: clears `LoadPresent` and holds `LoadSent_Req`
   - after the send hold: `MissionDone_Req`
7. `Mock_Complete` becomes true after the delivery result is reported.
8. With auto-cycle enabled, the next pallet is not added until delivery returns
   to phase `0` and `Movu_IL1_LiftIN.LoadPresent` is false.

`Mock_HandshakeDelayScans` defaults to `200` and controls each handshake hold.
The pallet-delete command clears conveyor `PalletPresent`; this is the simulated
transfer off the conveyor while the normal Ignition mission continues. Starting
in state 31, the routine also holds `PALLET-1` in `LoadBarcode` and
`LoadCurrentBarcode`, with load-moved reason code `1`, so delivery and
lift-load-moved validation receive valid data.

Use `Mock_Reset` to clear the simulated pallet. `Mock_ErrorCode` is `1` if the
pallet never appears, `2` if pickup never removes it, and `99` for an invalid
state. The routine does not bypass safety; while `Mock_Enable` is true, it
drives only `MovedToPosition_Req`, `LoadReceived_Req`, and `MissionDone_Req`
for this bench simulation.

Reset also clears `Mock_StartPrevious`, ensuring an immediate start pulse after
reset is accepted as a rising edge.

## Ignition commands

The project includes gateway-scope helpers that address the program tags through
the existing `MovuMechelenPLC` OPC device:

```python
movulift.runtime.plcmock.reset_cycle()
movulift.runtime.plcmock.start_cycle()
movulift.runtime.plcmock.start_cycle(auto_cycle=True)
movulift.runtime.plcmock.status()
movulift.runtime.plcmock.stop_cycle()
```

`start_cycle()` resets first and waits for Ignition to publish a pickup mission
to `Movu_IL1_LiftOUT.MissionReady`. It then enables the routine and pulses
`Mock_Start`, so the pallet is not presented before the pickup grant. Before
the wait, it publishes `PALLET-1` into `LoadBarcode` and `LoadCurrentBarcode`
and sets load-moved reason code `1`; `reset_cycle()` clears that barcode data.
Use `status()` to poll `Mock_State`, `Mock_Busy`, `Mock_Complete`,
`Mock_Error`, and `Mock_ErrorCode`. `stop_cycle()` calls `reset_cycle()` so the
simulated handshake inputs and pallet are cleared safely.

`grant_wait_ms` defaults to `15000`. If the wait times out, first verify the
Ignition Designer is in Comm Read/Write and that the PLC's `Movu_IL1_LiftOUT`
tags have external access to allow the integration writes.

`reset_cycle()` also advances `Movu/Run/StartId`. The gateway timer uses that
value as the retained-area state boundary, so both pickup and delivery legs
are rebuilt at their idle state. This clears a stale delivery `-30/9042` from
an earlier premature `LoadPresent` cycle.
