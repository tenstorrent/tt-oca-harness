// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

// Bridge an AXI memory port onto a memory macro and forward an AXI-Lite CSR port.
//
// The two ports are independent; there is no address decode between them.
// The memory port subtracts MEM_BASE_ADDR from AW and AR addresses and feeds
// axi_to_detailed_mem. The macro must be pipelined: it takes a request every clock and returns
// read data on the next clock; mem_req_o carries the clock the macro runs on. READ_FLOP_STAGES
// registers that read word, check bits included, and its valid that many more times before
// the ECC or parity check and axi_to_mem, whose response buffer is sized to the total latency
// so the extra stages cost latency but not throughput.
// With READ_ONLY set, writes are acknowledged but never reach the macro, and mem_req_t needs
// only the clk, req and addr fields.
//
// ENABLE_ECC stores each word with Hsiao SECDED check bits (72/64 or 39/32), so the macro
// data fields are MEM_DATA_WIDTH plus 8 or 7 bits wide and every macro write covers a whole
// word. A write that does not cover the whole word is a read-modify-write: the memory port
// stalls for READ_FLOP_STAGES + 2 clocks while the word is read, merged and written back. A read
// that finds a single-bit error returns corrected data and writes the corrected word back,
// unless a later write to that word is already in flight. A read that finds a double-bit
// error answers SLVERR; a read-modify-write that does so answers SLVERR and leaves the word
// unchanged. Without INIT_WORDS the ECC does not initialize the macro: every word must be
// written whole before its first read or partial write, or it may decode as an error.
//
// ENABLE_PARITY stores one odd parity bit per data byte above the data bits, so the macro data
// fields are MEM_DATA_WIDTH plus MEM_DATA_WIDTH/8 bits wide and each byte lane writes its
// parity bit with its data. A read with any byte failing parity answers SLVERR.
//
// INIT_WORDS > 0 writes zero data with valid check bits to word addresses 0 to INIT_WORDS - 1,
// one word per clock, after every reset. No memory-port request is granted until then, and
// init_done_o rises on the clock edge that writes the last word.
//
// The CSR port subtracts CSR_BASE_ADDR from AW and AR addresses and forwards all traffic to
// csr_out_*.

module memory_interface #(

  parameter int unsigned MEM_ADDR_WIDTH   = 0,              // Memory AXI address width; at most 64.
  parameter int unsigned MEM_DATA_WIDTH   = 0,              // Memory AXI and bank data width; one
                                                            // of 32, 64, 128, 256, 512 or 1024.
  parameter int unsigned MEM_ID_WIDTH     = 0,              // Memory ID width.
  parameter type mem_req_t                = logic,          // Macro request type: clk, req and
                                                            // a word addr; we, wdata and a bit
                                                            // wmask unless READ_ONLY. wdata and
                                                            // wmask include the check bits.
  parameter type mem_rsp_t                = logic,          // Macro response type: rdata,
                                                            // including the check bits.
  parameter bit  READ_ONLY                = 1'b0,           // Never forward writes to the macro.
  parameter int unsigned READ_FLOP_STAGES = 0,              // Flop stages added on the macro
                                                            // read data and its valid.
  parameter bit  ENABLE_ECC               = 1'b0,           // Store SECDED check bits with each
                                                            // word; MEM_DATA_WIDTH 32 or 64.
  parameter bit  ENABLE_PARITY            = 1'b0,           // Store odd parity per data byte;
                                                            // excludes ENABLE_ECC.
  parameter int unsigned INIT_WORDS       = 0,              // Words zeroed after reset before
                                                            // any request is granted; 0
                                                            // disables. Not with READ_ONLY.
  parameter type mem_axi_req_t            = logic,          // AXI memory request type.
  parameter type mem_axi_resp_t           = logic,          // AXI memory response type.

  parameter int unsigned CSR_ADDR_WIDTH   = 0,              // CSR AXI-Lite address width; at most
                                                            // 64.
  parameter int unsigned CSR_DATA_WIDTH   = 0,              // Data width of both CSR AXI-Lite
                                                            // ports; 32 or 64.
  parameter type csr_axil_req_t           = logic,          // CSR AXI-Lite request type.
  parameter type csr_axil_resp_t          = logic,          // CSR AXI-Lite response type.

  parameter logic [31:0] CSR_BASE_ADDR    = 0,              // Subtracted from CSR AW and AR
                                                            // addresses; must be aligned to
                                                            // CSR_DATA_WIDTH/8 bytes.
  parameter logic [31:0] MEM_BASE_ADDR    = 0               // Subtracted from memory AW and AR
                                                            // addresses; must be aligned to
                                                            // MEM_DATA_WIDTH/8 bytes.
) (
  input   logic                           clk_i,            // System clock.
  input   logic                           rst_ni,           // Async reset, active-low.

  input   mem_axi_req_t                   mem_axi_req_i,    // AXI memory slave request; addresses
                                                            // are offset by MEM_BASE_ADDR before
                                                            // axi_to_mem.
  output  mem_axi_resp_t                  mem_axi_resp_o,   // AXI memory slave response.

  input   csr_axil_req_t                  csr_in_axil_req_i, // Inbound CSR AXI-Lite request.
  output  csr_axil_resp_t                 csr_in_axil_resp_o, // Inbound CSR AXI-Lite response.

  output csr_axil_req_t                   csr_out_axil_req_o, // csr_in_axil_req_i with
                                                              // CSR_BASE_ADDR subtracted from the
                                                              // AW and AR addresses.
  input  csr_axil_resp_t                  csr_out_axil_resp_i, // Forwarded CSR AXI-Lite response.

  output mem_req_t                        mem_req_o,        // Macro request.
  input  mem_rsp_t                        mem_rsp_i,        // Macro read data, returned on the
                                                            // clock after mem_req_o.req; the
                                                            // read flop stages follow it.
  output                                  busy_o,           // High while a memory-port
                                                            // transaction, an ECC write-back or
                                                            // the reset zeroing is in progress.
  output logic                            rdata_correctable_err_o,   // Pulse per macro read with
                                                                     // a single-bit ECC error.
  output logic                            rdata_uncorrectable_err_o, // Pulse per macro read with
                                                                     // a double-bit ECC error or
                                                                     // a parity error.
  output logic                            init_done_o       // High once the INIT_WORDS zeroing
                                                            // after reset is done; always high
                                                            // when INIT_WORDS is 0.
);

  `include "axi/typedef.svh"
  `include "ocah_assert.svh"

  ////////////////
  // Assertions //
  ////////////////

  // AXI4 Memory Interface Parameter Validation
  `OCAH_ASSERT_STATIC(MemAddrWidthCheck_A, MEM_ADDR_WIDTH <= 64,
                      "MEM_ADDR_WIDTH must be at most 64")
  `OCAH_ASSERT_STATIC(MemDataWidthCheck_A, MEM_DATA_WIDTH inside {32, 64, 128, 256, 512, 1024},
                      "MEM_DATA_WIDTH must be a power of two from 32 to 1024")
  `OCAH_ASSERT_STATIC(MemAxiReqIAwAddrWidth_A, $bits(mem_axi_req_i.aw.addr) == MEM_ADDR_WIDTH,
                      "mem_axi_req_i.aw.addr is not the correct width")
  `OCAH_ASSERT_STATIC(MemAxiReqIWDataWidth_A, $bits(mem_axi_req_i.w.data) == MEM_DATA_WIDTH,
                      "mem_axi_req_i.w.data is not the correct width")
  `OCAH_ASSERT_STATIC(MemAxiReqIWStrbWidth_A, $bits(mem_axi_req_i.w.strb) == MEM_DATA_WIDTH / 8,
                      "mem_axi_req_i.w.strb is not the correct width")
  `OCAH_ASSERT_STATIC(MemAxiReqIAwIdWidth_A, $bits(mem_axi_req_i.aw.id) == MEM_ID_WIDTH,
                      "mem_axi_req_i.aw.id is not the correct width")
  `OCAH_ASSERT_STATIC(MemAxiReqIArIdWidth_A, $bits(mem_axi_req_i.ar.id) == MEM_ID_WIDTH,
                      "mem_axi_req_i.ar.id is not the correct width")
  `OCAH_ASSERT_STATIC(MemAxiReqIArAddrWidth_A, $bits(mem_axi_req_i.ar.addr) == MEM_ADDR_WIDTH,
                      "mem_axi_req_i.ar.addr is not the correct width")
  `OCAH_ASSERT_STATIC(MemAxiRespOBIdWidth_A, $bits(mem_axi_resp_o.b.id) == MEM_ID_WIDTH,
                      "mem_axi_resp_o.b.id is not the correct width")
  `OCAH_ASSERT_STATIC(MemAxiRespORIdWidth_A, $bits(mem_axi_resp_o.r.id) == MEM_ID_WIDTH,
                      "mem_axi_resp_o.r.id is not the correct width")
  `OCAH_ASSERT_STATIC(MemAxiRespORDataWidth_A, $bits(mem_axi_resp_o.r.data) == MEM_DATA_WIDTH,
                      "mem_axi_resp_o.r.data is not the correct width")


  // AXI4-Lite CSR Interface Parameter Validation
  `OCAH_ASSERT_STATIC(CsrAddrWidthCheck_A, CSR_ADDR_WIDTH <= 64,
                      "CSR_ADDR_WIDTH must be at most 64")
  `OCAH_ASSERT_STATIC(CsrDataWidthCheck_A, CSR_DATA_WIDTH inside {32, 64},
                      "CSR_DATA_WIDTH must be 32 or 64")
  `OCAH_ASSERT_STATIC(CsrInAxilReqIAwAddrWidth_A, $bits(csr_in_axil_req_i.aw.addr)
                      == CSR_ADDR_WIDTH, "csr_in_axil_req_i.aw.addr is not the correct width")
  `OCAH_ASSERT_STATIC(CsrInAxilReqIWDataWidth_A, $bits(csr_in_axil_req_i.w.data) == CSR_DATA_WIDTH,
                      "csr_in_axil_req_i.w.data is not the correct width")
  `OCAH_ASSERT_STATIC(CsrInAxilReqIWStrbWidth_A, $bits(csr_in_axil_req_i.w.strb)
                      == CSR_DATA_WIDTH / 8, "csr_in_axil_req_i.w.strb is not the correct width")
  `OCAH_ASSERT_STATIC(CsrInAxilReqIArAddrWidth_A, $bits(csr_in_axil_req_i.ar.addr)
                      == CSR_ADDR_WIDTH, "csr_in_axil_req_i.ar.addr is not the correct width")
  `OCAH_ASSERT_STATIC(CsrInAxilRespORDataWidth_A, $bits(csr_in_axil_resp_o.r.data)
                      == CSR_DATA_WIDTH, "csr_in_axil_resp_o.r.data is not the correct width")
  `OCAH_ASSERT_STATIC(CsrOutAxilRespIBRespWidth_A, $bits(csr_out_axil_resp_i.b.resp) == 2,
                      "csr_out_axil_resp_i.b.resp is not the correct width")
  `OCAH_ASSERT_STATIC(CsrOutAxilRespIRRespWidth_A, $bits(csr_out_axil_resp_i.r.resp) == 2,
                      "csr_out_axil_resp_i.r.resp is not the correct width")
  `OCAH_ASSERT_STATIC(CsrOutAxilRespIRDataWidth_A, $bits(csr_out_axil_resp_i.r.data)
                      == CSR_DATA_WIDTH, "csr_out_axil_resp_i.r.data is not the correct width")
  `OCAH_ASSERT_STATIC(CsrOutAxilReqOAwAddrWidth_A, $bits(csr_out_axil_req_o.aw.addr)
                      == CSR_ADDR_WIDTH, "csr_out_axil_req_o.aw.addr is not the correct width")
  `OCAH_ASSERT_STATIC(CsrOutAxilReqOWDataWidth_A, $bits(csr_out_axil_req_o.w.data)
                      == CSR_DATA_WIDTH, "csr_out_axil_req_o.w.data is not the correct width")
  `OCAH_ASSERT_STATIC(CsrOutAxilReqOWStrbWidth_A, $bits(csr_out_axil_req_o.w.strb)
                      == CSR_DATA_WIDTH / 8, "csr_out_axil_req_o.w.strb is not the correct width")
  `OCAH_ASSERT_STATIC(CsrOutAxilReqOArAddrWidth_A, $bits(csr_out_axil_req_o.ar.addr)
                      == CSR_ADDR_WIDTH, "csr_out_axil_req_o.ar.addr is not the correct width")


  // General Parameter Validation
  localparam int unsigned WordOffset = $clog2(MEM_DATA_WIDTH / 8);
  localparam int unsigned MacroAddrWidth = $bits(mem_req_o.addr);
  localparam int unsigned StrbWidth = MEM_DATA_WIDTH / 8;
  localparam int unsigned EccWidth = !ENABLE_ECC ? 0 : (MEM_DATA_WIDTH == 64) ? 8 : 7;
  localparam int unsigned ParityWidth = ENABLE_PARITY ? StrbWidth : 0;
  localparam int unsigned MacroDataWidth = MEM_DATA_WIDTH + EccWidth + ParityWidth;
  localparam int unsigned MacroReadLatency = 1 + READ_FLOP_STAGES;

  `OCAH_ASSERT_STATIC(MacroAddrWidthCheck_A, MacroAddrWidth + WordOffset <= MEM_ADDR_WIDTH,
                      "mem_req_o.addr is wider than the word address of the memory port")
  `OCAH_ASSERT_STATIC(MemRspRDataWidth_A, $bits(mem_rsp_i.rdata) == MacroDataWidth,
                      "mem_rsp_i.rdata is not MEM_DATA_WIDTH plus the check bits wide")
  `OCAH_ASSERT_STATIC(EccDataWidthCheck_A, !ENABLE_ECC || MEM_DATA_WIDTH inside {32, 64},
                      "ENABLE_ECC needs MEM_DATA_WIDTH 32 or 64")
  `OCAH_ASSERT_STATIC(EccOrParityCheck_A, !(ENABLE_ECC && ENABLE_PARITY),
                      "ENABLE_ECC and ENABLE_PARITY are exclusive")
  `OCAH_ASSERT_STATIC(InitWordsCheck_A,
                      INIT_WORDS == 0 || (!READ_ONLY && INIT_WORDS <= 2 ** MacroAddrWidth),
                      "INIT_WORDS needs a writable macro and must fit its address range")
  `OCAH_ASSERT_STATIC(BaseAddrAlignCheck_A, (MEM_BASE_ADDR & ((1 << $clog2(MEM_DATA_WIDTH / 8)
                      ) - 1)) == 0, "MEM_BASE_ADDR must be aligned to the MEM_DATA_WIDTH bus width")
  `OCAH_ASSERT_STATIC(CsrBaseAddrAlignCheck_A, (CSR_BASE_ADDR & ((1 << $clog2(CSR_DATA_WIDTH / 8)
                      ) - 1)) == 0, "CSR_BASE_ADDR must be aligned to the CSR_DATA_WIDTH bus width")

  //////////////////////////////
  // AXI4 to Memory Interface //
  //////////////////////////////


  // Memory address translation - modify addresses directly in struct access
  mem_axi_req_t mem_axi_req_mem;

  // Pass through all signals but translate addresses
  always_comb begin
    mem_axi_req_mem             = mem_axi_req_i;
    mem_axi_req_mem.aw.addr     = mem_axi_req_i.aw.addr - MEM_BASE_ADDR;
    mem_axi_req_mem.ar.addr     = mem_axi_req_i.ar.addr - MEM_BASE_ADDR;
  end

  logic                      axi_to_mem_busy;
  logic                      axi_to_mem_req;
  logic                      axi_to_mem_gnt;
  logic                      axi_to_mem_we;
  logic [MEM_ADDR_WIDTH-1:0] axi_to_mem_addr;
  logic [MEM_DATA_WIDTH-1:0] axi_to_mem_wdata;
  logic [StrbWidth-1:0]      axi_to_mem_strb;
  logic                      axi_to_mem_rvalid;
  logic [MEM_DATA_WIDTH-1:0] axi_to_mem_rdata;
  logic                      axi_to_mem_err;

  axi_to_detailed_mem #(
    .axi_req_t      (mem_axi_req_t),
    .axi_resp_t     (mem_axi_resp_t),
    .AddrWidth      (MEM_ADDR_WIDTH),
    .DataWidth      (MEM_DATA_WIDTH),
    .IdWidth        (MEM_ID_WIDTH),
    .UserWidth      (1),
    .NumBanks       (1),
    .BufDepth       (MacroReadLatency)
  ) u_axi_to_mem (
    .clk_i          (clk_i),
    .rst_ni         (rst_ni),

    .busy_o         (axi_to_mem_busy),

    .axi_req_i      (mem_axi_req_mem),
    .axi_resp_o     (mem_axi_resp_o),

    .mem_req_o      (axi_to_mem_req),
    .mem_gnt_i      (axi_to_mem_gnt),
    .mem_addr_o     (axi_to_mem_addr),
    .mem_wdata_o    (axi_to_mem_wdata),
    .mem_strb_o     (axi_to_mem_strb),
    .mem_atop_o     (/* UNUSED */),
    .mem_lock_o     (/* UNUSED */),
    .mem_we_o       (axi_to_mem_we),
    .mem_id_o       (/* UNUSED */),
    .mem_user_o     (/* UNUSED */),
    .mem_cache_o    (/* UNUSED */),
    .mem_prot_o     (/* UNUSED */),
    .mem_qos_o      (/* UNUSED */),
    .mem_region_o   (/* UNUSED */),
    .mem_rvalid_i   (axi_to_mem_rvalid),
    .mem_rdata_i    (axi_to_mem_rdata),
    .mem_err_i      (axi_to_mem_err),
    .mem_exokay_i   (1'b0)
  );

  ///////////////////////////
  // Macro Access Pipeline //
  ///////////////////////////

  // One slot per clock of read latency. A slot enters with the macro access issued that clock
  // and leaves on the clock the macro returns its read data.
  typedef struct packed {
    logic                      owes_axi_rsp;   // axi_to_mem waits for this slot's response.
    logic                      checks_rdata;   // The returned word is ECC-checked.
    logic                      is_rmw;         // Read half of a read-modify-write.
    logic                      writes_word;    // The access changes the word at word_addr.
    logic [MacroAddrWidth-1:0] word_addr;      // Macro word address.
    logic [MEM_DATA_WIDTH-1:0] rmw_wdata;      // Write data of a read-modify-write.
    logic [StrbWidth-1:0]      rmw_strb;       // Write strobe of a read-modify-write.
  } macro_access_t;

  macro_access_t [MacroReadLatency-1:0] macro_access_pipe_q;
  macro_access_t                    macro_access_issued;
  macro_access_t                    macro_access_returned;

  // A pending ECC write-back or read-modify-write holds the macro port, so axi_to_mem is
  // granted only while neither is pending.
  logic                      ecc_writeback_valid_q;
  logic [MacroAddrWidth-1:0] ecc_writeback_addr_q;
  logic [MacroDataWidth-1:0] ecc_writeback_word_q;
  logic                      ecc_writeback_load;
  logic [MacroDataWidth-1:0] ecc_writeback_word_d;
  logic                      rmw_pending_q;

  logic                      axi_to_mem_accept;
  logic                      axi_to_mem_is_rmw;
  logic [MacroAddrWidth-1:0] axi_to_mem_word_addr;

  logic                      init_active_q;
  logic [MacroAddrWidth-1:0] init_addr_q;

  assign axi_to_mem_gnt       = ~init_active_q & ~ecc_writeback_valid_q & ~rmw_pending_q;
  assign axi_to_mem_accept    = axi_to_mem_req & axi_to_mem_gnt;
  assign axi_to_mem_is_rmw    = ENABLE_ECC && !READ_ONLY && axi_to_mem_we && !(&axi_to_mem_strb);
  assign axi_to_mem_word_addr = axi_to_mem_addr[WordOffset +: MacroAddrWidth];

  always_comb begin
    macro_access_issued              = '0;
    macro_access_issued.owes_axi_rsp = axi_to_mem_accept;
    macro_access_issued.checks_rdata = (ENABLE_ECC || ENABLE_PARITY) && axi_to_mem_accept &&
                                       (!axi_to_mem_we || axi_to_mem_is_rmw);
    macro_access_issued.is_rmw       = axi_to_mem_accept && axi_to_mem_is_rmw;
    macro_access_issued.writes_word  = !READ_ONLY && axi_to_mem_accept && axi_to_mem_we;
    macro_access_issued.word_addr    = axi_to_mem_word_addr;
    macro_access_issued.rmw_wdata    = axi_to_mem_wdata;
    macro_access_issued.rmw_strb     = axi_to_mem_strb;
  end

  always_ff @(posedge clk_i or negedge rst_ni) begin
    if (!rst_ni) begin
      macro_access_pipe_q <= '0;
    end else begin
      macro_access_pipe_q[0] <= macro_access_issued;
      for (int unsigned i = 1; i < MacroReadLatency; i++) begin
        macro_access_pipe_q[i] <= macro_access_pipe_q[i-1];
      end
    end
  end

  assign macro_access_returned = macro_access_pipe_q[MacroReadLatency-1];

  // axi_to_mem expects a response for writes as well as reads.
  assign axi_to_mem_rvalid = macro_access_returned.owes_axi_rsp;

  // Stage s holds the read word of macro_access_pipe_q[s], so the last stage lines up with
  // macro_access_returned.
  logic [READ_FLOP_STAGES:0][MacroDataWidth-1:0] read_flop_rdata;
  logic [MacroDataWidth-1:0]                     macro_rdata_returned;

  assign read_flop_rdata[0] = mem_rsp_i.rdata;

  for (genvar stage = 1; stage <= READ_FLOP_STAGES; stage++) begin : gen_read_flop_stage
    always_ff @(posedge clk_i) begin
      if (macro_access_pipe_q[stage-1].owes_axi_rsp) begin
        read_flop_rdata[stage] <= read_flop_rdata[stage-1];
      end
    end
  end

  assign macro_rdata_returned = read_flop_rdata[READ_FLOP_STAGES];

  //////////////////////////
  // ECC and Parity Check //
  //////////////////////////

  logic [MacroDataWidth-1:0] macro_wdata_encoded;
  logic [MacroDataWidth-1:0] macro_zero_word;
  logic [MEM_DATA_WIDTH-1:0] macro_rdata_corrected;
  logic [1:0]                macro_rdata_err;

  if (ENABLE_PARITY) begin : gen_parity
    logic [StrbWidth-1:0] wdata_parity;
    logic [StrbWidth-1:0] rdata_parity_mismatch;

    for (genvar i = 0; i < StrbWidth; i++) begin : gen_byte_parity
      assign wdata_parity[i]          = ~^axi_to_mem_wdata[8*i+:8];
      assign rdata_parity_mismatch[i] = macro_rdata_returned[MEM_DATA_WIDTH+i] ==
                                        ^macro_rdata_returned[8*i+:8];
    end

    assign macro_wdata_encoded   = {wdata_parity, axi_to_mem_wdata};
    assign macro_zero_word       = {{StrbWidth{1'b1}}, {MEM_DATA_WIDTH{1'b0}}};
    assign macro_rdata_corrected = macro_rdata_returned[MEM_DATA_WIDTH-1:0];
    assign macro_rdata_err       = {|rdata_parity_mismatch, 1'b0};
    assign ecc_writeback_word_d  = '0;
  end else if (!ENABLE_ECC) begin : gen_no_ecc
    assign macro_wdata_encoded   = axi_to_mem_wdata;
    assign macro_zero_word       = '0;
    assign macro_rdata_corrected = macro_rdata_returned;
    assign macro_rdata_err       = 2'b00;
    assign ecc_writeback_word_d  = '0;
  end else begin : gen_ecc
    logic [MEM_DATA_WIDTH-1:0] rmw_merged_data;

    for (genvar i = 0; i < StrbWidth; i++) begin : gen_rmw_merge
      assign rmw_merged_data[8*i+:8] = macro_access_returned.rmw_strb[i] ?
                                       macro_access_returned.rmw_wdata[8*i+:8] :
                                       macro_rdata_corrected[8*i+:8];
    end

    if (MEM_DATA_WIDTH == 64) begin : gen_secded_72_64
      prim_secded_pkg::secded_72_64_t rdata_decoded;

      assign rdata_decoded         = prim_secded_pkg::prim_secded_72_64_dec(macro_rdata_returned);
      assign macro_rdata_corrected = rdata_decoded.data;
      assign macro_rdata_err       = rdata_decoded.err;
      assign macro_wdata_encoded   = prim_secded_pkg::prim_secded_72_64_enc(axi_to_mem_wdata);
      assign macro_zero_word       = prim_secded_pkg::prim_secded_72_64_enc('0);
      assign ecc_writeback_word_d  = prim_secded_pkg::prim_secded_72_64_enc(
          macro_access_returned.is_rmw ? rmw_merged_data : macro_rdata_corrected);
    end else begin : gen_secded_39_32
      prim_secded_pkg::secded_39_32_t rdata_decoded;

      assign rdata_decoded         = prim_secded_pkg::prim_secded_39_32_dec(macro_rdata_returned);
      assign macro_rdata_corrected = rdata_decoded.data;
      assign macro_rdata_err       = rdata_decoded.err;
      assign macro_wdata_encoded   = prim_secded_pkg::prim_secded_39_32_enc(axi_to_mem_wdata);
      assign macro_zero_word       = prim_secded_pkg::prim_secded_39_32_enc('0);
      assign ecc_writeback_word_d  = prim_secded_pkg::prim_secded_39_32_enc(
          macro_access_returned.is_rmw ? rmw_merged_data : macro_rdata_corrected);
    end
  end

  logic macro_rdata_correctable;
  logic macro_rdata_uncorrectable;
  logic later_write_to_returned_word;

  assign macro_rdata_correctable   = macro_access_returned.checks_rdata & macro_rdata_err[0];
  assign macro_rdata_uncorrectable = macro_access_returned.checks_rdata & macro_rdata_err[1];

  assign axi_to_mem_rdata = macro_rdata_corrected;
  assign axi_to_mem_err   = macro_rdata_uncorrectable;

  // Writing back a corrected word would undo a write to that word issued after the read.
  always_comb begin
    later_write_to_returned_word = macro_access_issued.writes_word &&
        (macro_access_issued.word_addr == macro_access_returned.word_addr);
    for (int unsigned i = 0; i + 1 < MacroReadLatency; i++) begin
      later_write_to_returned_word |= macro_access_pipe_q[i].writes_word &&
          (macro_access_pipe_q[i].word_addr == macro_access_returned.word_addr);
    end
  end

  assign ecc_writeback_load = !READ_ONLY && macro_access_returned.checks_rdata &&
                              !macro_rdata_uncorrectable &&
                              (macro_access_returned.is_rmw ||
                               (macro_rdata_correctable && !later_write_to_returned_word));

  always_ff @(posedge clk_i or negedge rst_ni) begin
    if (!rst_ni) begin
      ecc_writeback_valid_q   <= 1'b0;
      ecc_writeback_addr_q    <= '0;
      ecc_writeback_word_q    <= '0;
      rmw_pending_q           <= 1'b0;
      rdata_correctable_err_o   <= 1'b0;
      rdata_uncorrectable_err_o <= 1'b0;
    end else begin
      ecc_writeback_valid_q <= ecc_writeback_load;
      if (ecc_writeback_load) begin
        ecc_writeback_addr_q <= macro_access_returned.word_addr;
        ecc_writeback_word_q <= ecc_writeback_word_d;
      end
      if (macro_access_issued.is_rmw) begin
        rmw_pending_q <= 1'b1;
      end else if (macro_access_returned.is_rmw) begin
        rmw_pending_q <= 1'b0;
      end
      rdata_correctable_err_o   <= macro_rdata_correctable;
      rdata_uncorrectable_err_o <= macro_rdata_uncorrectable;
    end
  end

  if (INIT_WORDS > 0) begin : gen_init
    always_ff @(posedge clk_i or negedge rst_ni) begin
      if (!rst_ni) begin
        init_active_q <= 1'b1;
        init_addr_q   <= '0;
      end else if (init_active_q) begin
        init_addr_q <= init_addr_q + 1'b1;
        if (init_addr_q == MacroAddrWidth'(INIT_WORDS - 1)) begin
          init_active_q <= 1'b0;
        end
      end
    end
  end else begin : gen_no_init
    assign init_active_q = 1'b0;
    assign init_addr_q   = '0;
  end

  assign init_done_o = ~init_active_q;
  assign busy_o      = axi_to_mem_busy | ecc_writeback_valid_q | init_active_q;

  ///////////////////
  // Macro Request //
  ///////////////////

  assign mem_req_o.clk = clk_i;

  if (READ_ONLY) begin : gen_read_only
    assign mem_req_o.req  = axi_to_mem_accept & ~axi_to_mem_we;
    assign mem_req_o.addr = axi_to_mem_word_addr;
  end else begin : gen_read_write
    logic [MacroDataWidth-1:0] macro_wmask;

    `OCAH_ASSERT_STATIC(MemReqWDataWidth_A, $bits(mem_req_o.wdata) == MacroDataWidth,
                        "mem_req_o.wdata is not MEM_DATA_WIDTH plus the check bits wide")
    `OCAH_ASSERT_STATIC(MemReqWMaskWidth_A, $bits(mem_req_o.wmask) == MacroDataWidth,
                        "mem_req_o.wmask is not MEM_DATA_WIDTH plus the check bits wide")

    if (ENABLE_ECC) begin : gen_word_wmask
      assign macro_wmask = '1;
    end else begin : gen_byte_wmask
      for (genvar i = 0; i < StrbWidth; i++) begin : gen_wmask
        assign macro_wmask[8*i+:8] = {8{axi_to_mem_strb[i]}};
      end
      if (ENABLE_PARITY) begin : gen_parity_wmask
        assign macro_wmask[MEM_DATA_WIDTH+:StrbWidth] = axi_to_mem_strb;
      end
    end

    logic internal_write;

    // Reset zeroing and ECC write-backs take the macro port; axi_to_mem is not granted then.
    assign internal_write  = init_active_q | ecc_writeback_valid_q;
    assign mem_req_o.req   = internal_write | axi_to_mem_accept;
    assign mem_req_o.we    = internal_write | (axi_to_mem_we & ~axi_to_mem_is_rmw);
    assign mem_req_o.addr  = init_active_q         ? init_addr_q :
                             ecc_writeback_valid_q ? ecc_writeback_addr_q : axi_to_mem_word_addr;
    assign mem_req_o.wdata = init_active_q         ? macro_zero_word :
                             ecc_writeback_valid_q ? ecc_writeback_word_q : macro_wdata_encoded;
    assign mem_req_o.wmask = internal_write ? '1 : macro_wmask;
  end

  ///////////////////////////
  // CSR Port Translation //
  //////////////////////////

  // Pass through all signals but translate addresses
  always_comb begin
    csr_out_axil_req_o          = csr_in_axil_req_i;
    csr_out_axil_req_o.aw.addr  = csr_in_axil_req_i.aw.addr - CSR_BASE_ADDR;
    csr_out_axil_req_o.ar.addr  = csr_in_axil_req_i.ar.addr - CSR_BASE_ADDR;
  end

  assign csr_in_axil_resp_o = csr_out_axil_resp_i;

endmodule
