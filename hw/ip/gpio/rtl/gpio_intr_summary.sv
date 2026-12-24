// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

// Summarize the GPIO pins' sticky interrupt pending bits per 32-pin bank.
//
// Serves the read-only PENDING and ACTIVE register of each bank over AXI-Lite; bank b holds
// pins 32*b to 32*b+31, and pins past NUM_PINS read 0. A read returns 0 for each pin whose
// read filter is enabled and whose ARPROT requirement differs from the read's ARPROT; reads are
// taken one at a time so the response is masked with its own request's ARPROT. Drives one
// interrupt level per bank, registered on clk_i, that is high while any pin of the bank is
// pending and enabled; the bank levels are not filtered.

`include "ocah_assert.svh"
`include "ocah_registers.svh"

module gpio_intr_summary
  import gpio_pkg::AddrWidth;
  import gpio_pkg::gpio_axil_req_t;
  import gpio_pkg::gpio_axil_resp_t;
#(
  parameter int unsigned NUM_PINS = 67  // Number of GPIO pins summarized; sets the bank count to
                                        // NUM_PINS / 32 rounded up.
) (
  input  logic clk_i,                                   // SMC core clock, rising-edge triggered.
  input  logic rst_ni,                                  // Async reset, active-low, released
                                                        // synchronously to clk_i; clears the
                                                        // bank interrupts.

  input  gpio_axil_req_t  axil_req_i,                   // AXI-Lite request to the summary
                                                        // registers.
  output gpio_axil_resp_t axil_resp_o,                  // AXI-Lite response from the summary
                                                        // registers.

  input  logic [NUM_PINS-1:0] pin_interrupt_pending_i,  // INTERRUPT_STATUS.pending of each pin.
  input  logic [NUM_PINS-1:0] pin_interrupt_pending_enable_i,  // DATA_CTRL.interrupt_pending_enable
                                                               // of each pin.
  input  logic [NUM_PINS-1:0] pin_read_filter_enable_i,  // ACCESS_FILTER.read_filter_enable of
                                                         // each pin.
  input  logic [NUM_PINS-1:0][2:0] pin_arprot_requirement_i,  // ACCESS_FILTER.arprot_requirement
                                                              // of each pin.

  output logic [(NUM_PINS+31)/32-1:0] bank_interrupt_o  // Interrupt of each bank, active-high,
                                                        // registered on clk_i; high while any
                                                        // pin of the bank is pending and enabled.
);

  localparam int unsigned PinsPerBank = 32;
  localparam int unsigned NumBanks = (NUM_PINS + PinsPerBank - 1) / PinsPerBank;
  localparam int unsigned SummaryAddrWidth =
      gpio_intr_summary_reg_pkg::GPIO_INTR_SUMMARY_REG_MIN_ADDR_WIDTH;
  // PENDING[b] and ACTIVE[b] are word b of their 16-byte halves of the map.
  localparam int unsigned BankIndexWidth = 2;
  localparam int unsigned AddressableBanks = 1 << BankIndexWidth;

  `OCAH_ASSERT_STATIC(SummaryBankCountMatchesRegs_A,
                      NumBanks == gpio_intr_summary_reg_pkg::NUM_BANKS)
  `OCAH_ASSERT_STATIC(SummaryAddrFits_A, SummaryAddrWidth <= AddrWidth)
  `OCAH_ASSERT_STATIC(SummaryBanksAddressable_A, NumBanks <= AddressableBanks)

  logic [NumBanks*PinsPerBank-1:0] bank_pin_interrupt_pending;
  logic [NumBanks*PinsPerBank-1:0] bank_pin_interrupt_active;
  logic [NumBanks-1:0]             bank_interrupt_d;

  assign bank_pin_interrupt_pending = (NumBanks * PinsPerBank)'(pin_interrupt_pending_i);
  assign bank_pin_interrupt_active  = (NumBanks * PinsPerBank)'(
      pin_interrupt_pending_i & pin_interrupt_pending_enable_i);

  gpio_intr_summary_reg_pkg::gpio_intr_summary__in_t gpio_intr_summary_hwif_in;

  for (genvar bank = 0; bank < NumBanks; bank++) begin : gen_bank
    assign gpio_intr_summary_hwif_in.PENDING[bank].pending.next =
        bank_pin_interrupt_pending[bank*PinsPerBank +: PinsPerBank];
    assign gpio_intr_summary_hwif_in.ACTIVE[bank].active.next =
        bank_pin_interrupt_active[bank*PinsPerBank +: PinsPerBank];
    assign bank_interrupt_d[bank] = |bank_pin_interrupt_active[bank*PinsPerBank +: PinsPerBank];
  end

  `OCAH_FF(bank_interrupt_o, bank_interrupt_d, '0, clk_i, rst_ni)

  logic                              summary_reg_arready;
  gpio_pkg::data_t                   summary_reg_rdata;
  logic                              summary_read_accept;
  logic                              summary_read_complete;
  logic                              summary_read_outstanding_q;
  logic                              summary_read_outstanding_d;
  logic [2:0]                        summary_read_arprot_q;
  logic [BankIndexWidth-1:0]         summary_read_bank_index_q;
  logic [AddressableBanks*PinsPerBank-1:0] summary_read_pin_visible;

  assign axil_resp_o.ar_ready = summary_reg_arready & ~summary_read_outstanding_q;
  assign summary_read_accept = axil_req_i.ar_valid & axil_resp_o.ar_ready;
  assign summary_read_complete = axil_resp_o.r_valid & axil_req_i.r_ready;
  assign summary_read_outstanding_d =
      summary_read_accept ? 1'b1 : (summary_read_complete ? 1'b0 : summary_read_outstanding_q);

  `OCAH_FF(summary_read_outstanding_q, summary_read_outstanding_d, 1'b0, clk_i, rst_ni)
  `OCAH_FFL(summary_read_arprot_q, axil_req_i.ar.prot, summary_read_accept, '0, clk_i, rst_ni)
  `OCAH_FFL(summary_read_bank_index_q, axil_req_i.ar.addr[2+:BankIndexWidth], summary_read_accept,
            '0, clk_i, rst_ni)

  for (genvar pin = 0; pin < AddressableBanks * PinsPerBank; pin++) begin : gen_pin_visible
    if (pin < NUM_PINS) begin : gen_pin
      assign summary_read_pin_visible[pin] = !pin_read_filter_enable_i[pin] ||
          (pin_arprot_requirement_i[pin] == summary_read_arprot_q);
    end else begin : gen_no_pin
      assign summary_read_pin_visible[pin] = 1'b0;
    end
  end

  assign axil_resp_o.r.data = summary_reg_rdata &
      summary_read_pin_visible[summary_read_bank_index_q*PinsPerBank +: PinsPerBank];

  `OCAH_ASSERT_IF(SummaryReadResponseHasRequest_A, summary_read_outstanding_q, axil_resp_o.r_valid)

  gpio_intr_summary_reg u_gpio_intr_summary_reg (
    .clk(clk_i),
    .arst_n(rst_ni),

    .s_axil_awready(axil_resp_o.aw_ready),
    .s_axil_awvalid(axil_req_i.aw_valid),
    .s_axil_awaddr (axil_req_i.aw.addr[SummaryAddrWidth-1:0]),
    .s_axil_awprot (axil_req_i.aw.prot),
    .s_axil_wready (axil_resp_o.w_ready),
    .s_axil_wvalid (axil_req_i.w_valid),
    .s_axil_wdata  (axil_req_i.w.data),
    .s_axil_wstrb  (axil_req_i.w.strb),
    .s_axil_bready (axil_req_i.b_ready),
    .s_axil_bvalid (axil_resp_o.b_valid),
    .s_axil_bresp  (axil_resp_o.b.resp),
    .s_axil_arready(summary_reg_arready),
    .s_axil_arvalid(axil_req_i.ar_valid & ~summary_read_outstanding_q),
    .s_axil_araddr (axil_req_i.ar.addr[SummaryAddrWidth-1:0]),
    .s_axil_arprot (axil_req_i.ar.prot),
    .s_axil_rready (axil_req_i.r_ready),
    .s_axil_rvalid (axil_resp_o.r_valid),
    .s_axil_rdata  (summary_reg_rdata),
    .s_axil_rresp  (axil_resp_o.r.resp),
    .hwif_in(gpio_intr_summary_hwif_in)
  );

endmodule
