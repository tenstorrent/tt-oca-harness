// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

// Configure SMC peripheral instance counts and FIFO depths.
//
// Sets how many I3C, I2C, UART, telemetry, and AVSBus instances the SMC builds.
// FIFO and delay parameters here size those peripheral wrappers, and the I3C clock
// frequency and target count configure the I3C instances. Also sets the CPU
// cluster count for NDM reset requests and whether the output fabric omits the M-mode
// and Xvisor remap.

`ifndef SMC_CONFIG_PACKAGE_DEFINED
`define SMC_CONFIG_PACKAGE_DEFINED

package smc_config_pkg;

  ////////////////////
  // I3C Parameters //
  ////////////////////
  localparam int unsigned NumI3c = 6;    // a minimum of 3 is required, [0] for board level communication, [1] and [2] for interchiplet communication.
  localparam int unsigned I3cClkFreqHz = 200_000_000;  // frequency of the peripheral clock driving the I3C instances; sets their default bus timings, so keep it equal to PERIPHERALCLK_PERIOD in flows/synth/constraints/clock_periods.tcl.
  localparam int unsigned NumI3cTargets = 2;  // target addresses each I3C instance answers to on the bus.

  ////////////////////
  // I2C Parameters //
  ////////////////////

  localparam int unsigned NumI2c = 3;
  localparam int unsigned I2cControllerTxFifoDepth = 64;
  localparam int unsigned I2cControllerRxFifoDepth = 64;
  localparam int unsigned I2cTargetTxFifoDepth = 64;
  localparam int unsigned I2cTargetRxFifoDepth = 64;
  localparam int unsigned I2cInputDelayCycles = 0; // Round-trip delay for outputs to appear/loopback on the inputs, not including rise time. This is the input delay external to this IP, based on smc clock cycles.

  //////////////////////////
  // Telemetry Parameters //
  //////////////////////////

  localparam int unsigned NumTelemetryReceivers = 3;  // MAX: 16.
  localparam int unsigned TelemetryReceiverBufferDepth = 8;  // must be a power of two and >= 2.
  localparam int unsigned TelemetryReceiverMaxNumCountersPerMessage[NumTelemetryReceivers-1:0] = '{
      default: 4
  };  // # of counters you can receive as telemetry information in one burst.

  /////////////////////
  // UART Parameters //
  /////////////////////

  localparam int unsigned NumUart = 4;
  localparam int unsigned UartTxFifoDepth = 32;
  localparam int unsigned UartRxFifoDepth = 32;
  localparam int unsigned LogEngineFifoDepth = 4;
  localparam bit [NumUart-1:0] GenLogEngines = {NumUart{1'b1}};    // determines which UART instances have a log engine.

  ////////////////////
  // PWM Parameters //
  ////////////////////

  // PWM channel count, from the generated register map's PWM_PARAM array length.
  localparam int unsigned NumPwmOutputs =
      32'(smc_top_addrmap_pkg::SMC_TOP_SMC_PWM_PWM_PWM_PARAM_NUM);

  ///////////////////////
  // AVSBus Parameters //
  ///////////////////////

  localparam int unsigned AvsCommandFifoDepth = 8;
  localparam int unsigned AvsReadbackFifoDepth = 8;

  ////////////////////////////
  // CPU Control Parameters //
  ////////////////////////////

  localparam logic [7:0] CpuClusterCount = 4;       // number of CPU clusters in the system for NDM request.

  /////////////////////////////
  // Output Remap Parameters //
  /////////////////////////////

  localparam bit NoAddrRemap = 1'b0;

endpackage
`endif  // SMC_CONFIG_PACKAGE_DEFINED
