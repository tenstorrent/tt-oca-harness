// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

//-----------------------------------------------------------------------------
// SMC CPU memory DV collateral
//
// The CPU ROM/scratch/L1$ macros live inside smc_ip_integration.sv, so this is
// bound into that module rather than instantiated in the testbench: it reaches
// the macro interfaces and the macro arrays by upward name resolution, and
// smc_ip_integration itself carries no DV behaviour.
//
// Provides, for the SMC testbench only:
//   * observability counters (ROM / scratch read+write / dcache write)
//   * the firmware mailbox magic detector
//   * bank0 ECC fault-injection HOOK: a counter of scratch bank0 reads taken
//     while ecc_inject_sbe_i / ecc_inject_dbe_i are asserted. It does NOT
//     corrupt the macro response -- there is no force anywhere in this bench --
//     so nothing downstream observes DUT SECDED behaviour. Treat the counter as
//     evidence that the hook is reached and gated, never as ECC coverage.
//   * the codeword poke: an XOR of one or two bits into a stored word of a
//     scratch bank, an L1 cache tag or data array, or the ROM. The poke is
//     stimulus only; what the CPU's ECC or parity logic does with the word is
//     read from the DUT (cluster_ded_o, the bus error units).
//   * the +smc_rom_hex / +smc_scratch_ram_hex time-zero image backdoors
//
// The SMU wrapper testbench binds it too (hw/sys/smu/dv/tb/tb_wrapper_top.sv)
// for the image backdoors and the counters, with the inject inputs tied off
// and the poke inputs left open, so no poke fires there.
//
// The testbench drives ecc_inject_* and reads the counters through the bound
// instance; see hw/sys/smc/dv/tb/tb_top.sv.
//-----------------------------------------------------------------------------

`timescale 1ps / 1fs

module smc_cpu_mem_dv
  import chipyard_4core_mem_pkg::*;
(
  input logic clk_i,
  input logic rst_ni,

  // Bound into smc_ip_integration: these connect to that module's own
  // memory interfaces, which the bind port list resolves in its scope.
  input rom_req_t            rom_req_i,
  input scratch_ram_req_t    scratch_ram_req_i    [NumSramBanks-1:0],
  input l1_dcache_data_req_t l1_dcache_data_req_i [NumDcacheDataBanks-1:0],

  input logic ecc_inject_sbe_i,
  input logic ecc_inject_dbe_i,

  // Codeword poke. Scratch stores the full 72-bit ECC codeword, so XORing
  // bits into the array is a real corruption the CPU's ECC logic sees on the
  // next read -- one bit is correctable, two are not. Same posture as the
  // SEP testbench, which writes codewords into the macro arrays directly.
  //
  // ecc_poke_target_i selects the array (EccPoke* below), ecc_poke_bank_i the
  // bank of that array (all ones: every bank), ecc_poke_entry_i the word (all
  // ones: every word) and ecc_poke_bit_i the position of mask bit 0 in the
  // word. Target 0, bank 0 and bit 0 are scratch bank 0, bits [1:0].
  input logic        ecc_poke_en_i,
  input logic [31:0] ecc_poke_entry_i,
  input logic [1:0]  ecc_poke_mask_i,
  input logic [2:0]  ecc_poke_target_i,
  input logic [5:0]  ecc_poke_bank_i,
  input logic [7:0]  ecc_poke_bit_i
);

  localparam logic [31:0] FwMagic = 32'hACAF_ACA1;

  localparam int unsigned ScratchWords = 1 << Smc4coreScratchRamAddrWidth;
  // Bank/entry decode: smc_scratch_map_pkg, whose header names the RDL and
  // architecture-document sources of the geometry and the DV-owned interleave
  // assumptions. Imported rather than restated so the loader and the tb_top
  // peeks cannot drift apart.
  localparam int unsigned BankStripeBytes = smc_scratch_map_pkg::ScratchBankStripeBytes;
  localparam int unsigned BytesPerEntry = smc_scratch_map_pkg::ScratchBytesPerEntry;
  localparam int unsigned BanksPerGroup = smc_scratch_map_pkg::ScratchBanksPerGroup;
  localparam int unsigned GroupBytes = smc_scratch_map_pkg::ScratchGroupBytes;
  // Staging depth for the +smc_scratch_ram_hex backdoor, in 64-bit words.
  //
  // Anything past the end of this array is dropped by $readmemh, and a
  // truncated image boots into whatever the tail of it happened to be, so the
  // cap has to sit well above the largest firmware image in this tree rather
  // than near it. 32768 words is 256 KB, a quarter of the 1 MB scratch
  // (NumSramBanks * ScratchWords * BytesPerEntry), and the array is
  // per-bank so raising it further costs NumSramBanks times as much
  // simulator memory. Over-length is reported below rather than left silent.
  localparam int unsigned MaxLinearWords = 32768;

  logic        magic_hit_scratch;
  logic        magic_hit_dcache;
  logic [31:0] fw_mailbox_q;
  logic        fw_mailbox_valid_q;
  logic [31:0] dcache_data_write_count_q;
  logic [31:0] rom_read_count_q;
  logic [31:0] scratch_ram_read_count_q;
  logic [31:0] scratch_ram_write_count_q;
  // Per-bank read counters: which of the 32 scratch banks the CPU actually
  // fetched from, so a caller can check an image's bank residency rather than
  // only that some scratch read happened.
  logic [NumSramBanks-1:0][31:0] scratch_ram_bank_read_count_q;
  logic        scratch0_inject_fire_q;

  // Counts scratch bank0 reads taken while an inject pin is asserted. No data
  // is corrupted: there is no force on smc_ip_integration's response net here
  // or in tb_top. A consumer of this counter is observing the hook's gating,
  // not the CPU's ECC response.
  always_ff @(posedge scratch_ram_req_i[0].clk or negedge rst_ni) begin
    if (!rst_ni) begin
      scratch0_inject_fire_q <= 1'b0;
    end else begin
      scratch0_inject_fire_q <= scratch_ram_req_i[0].en &&
                !scratch_ram_req_i[0].wmode &&
                (ecc_inject_sbe_i || ecc_inject_dbe_i);
    end
  end

  // ------------------------------------------------------------------
  // Codeword poke (rising edge of ecc_poke_en_i)
  // ------------------------------------------------------------------
  localparam logic [2:0] EccPokeScratch = 3'd0;
  localparam logic [2:0] EccPokeDcacheData = 3'd1;
  localparam logic [2:0] EccPokeDcacheTag = 3'd2;
  localparam logic [2:0] EccPokeIcacheData = 3'd3;
  localparam logic [2:0] EccPokeIcacheTag = 3'd4;
  localparam logic [2:0] EccPokeRom = 3'd5;
  localparam logic [31:0] EccPokeAllEntries = '1;
  localparam logic [5:0] EccPokeAllBanks = '1;

  logic ecc_poke_en_q;
  logic ecc_poke_fire;
  // The selection the bank 0 codeword leaves use: one word of scratch bank 0,
  // bits [1:0]. It keeps the single statement it always had; every other
  // selection goes through the per-bank blocks below.
  logic ecc_poke_bank0_word;
  assign ecc_poke_fire = ecc_poke_en_i && !ecc_poke_en_q;
  assign ecc_poke_bank0_word = ecc_poke_target_i == EccPokeScratch && ecc_poke_bank_i == '0 &&
      ecc_poke_bit_i == '0 && ecc_poke_entry_i != EccPokeAllEntries;
  always @(posedge clk_i) begin
    ecc_poke_en_q <= ecc_poke_en_i;
    if (ecc_poke_en_i && !ecc_poke_en_q && ecc_poke_bank0_word) begin
      u_mems.gen_scratch_rams[0].u_mem.u_mem.mem[ecc_poke_entry_i][1:0] <=
                u_mems.gen_scratch_rams[0].u_mem.u_mem.mem[ecc_poke_entry_i][1:0]
                ^ ecc_poke_mask_i;
    end
    if (ecc_poke_fire) begin
      $display("[smc_cpu_mem_dv] ECC poke: target %0d bank %0d entry %0d bits [%0d+:2] ^= 2'b%b",
               ecc_poke_target_i, ecc_poke_bank_i, ecc_poke_entry_i, ecc_poke_bit_i,
               ecc_poke_mask_i);
    end
  end

  // Codeword width of the selected array, for a caller that has to place a
  // flip in each codeword of a row: the data width of the memory interface
  // type of chipyard_4core_mem_pkg over its write-mask width (one mask bit per
  // codeword). Bench stimulus placement, not a documented value.
  localparam scratch_ram_req_t ScratchReqShape = '0;
  localparam l1_dcache_data_req_t DcacheDataReqShape = '0;
  localparam l1_dcache_tag_req_t DcacheTagReqShape = '0;
  localparam l1_icache_data_req_t IcacheDataReqShape = '0;
  localparam l1_icache_tag_req_t IcacheTagReqShape = '0;
  localparam rom_req_t RomReqShape = '0;
  logic [7:0] ecc_poke_codeword_bits;
  always_comb begin
    unique case (ecc_poke_target_i)
      EccPokeScratch: begin
        ecc_poke_codeword_bits = 8'($bits(ScratchReqShape.wdata) / $bits(ScratchReqShape.wmask));
      end
      EccPokeDcacheData: begin
        ecc_poke_codeword_bits =
            8'($bits(DcacheDataReqShape.wdata) / $bits(DcacheDataReqShape.wmask));
      end
      EccPokeDcacheTag: begin
        ecc_poke_codeword_bits =
            8'($bits(DcacheTagReqShape.wdata) / $bits(DcacheTagReqShape.wmask));
      end
      EccPokeIcacheData: begin
        ecc_poke_codeword_bits =
            8'($bits(IcacheDataReqShape.wdata) / $bits(IcacheDataReqShape.wmask));
      end
      EccPokeIcacheTag: begin
        ecc_poke_codeword_bits =
            8'($bits(IcacheTagReqShape.wdata) / $bits(IcacheTagReqShape.wmask));
      end
      EccPokeRom: begin
        ecc_poke_codeword_bits = 8'($bits(RomReqShape.wdata) / $bits(RomReqShape.wmask));
      end
      default: ecc_poke_codeword_bits = '0;
    endcase
  end

  // One block per bank of each array: a generate index in a hierarchical
  // name has to be a constant. MEM is the macro's storage array. The XOR is a
  // non-blocking assignment, as the macro's own write to the array is; each
  // pass of the loop names a different word. The bank 0 single-word selection
  // above is excluded, so it never reaches this loop.
  // Not compiled under Verilator, which rejects a second clocked block that
  // writes a macro's storage array (MULTIDRIVEN): there only the bank 0
  // single-word selection above pokes, and the leaves that use any other
  // selection are VCS only.
`ifndef VERILATOR
  `define SMC_ECC_POKE_BANK(TARGET, BANK, MEM)                                             \
    always @(posedge clk_i) begin                                                         \
      if (ecc_poke_fire && !ecc_poke_bank0_word && ecc_poke_target_i == (TARGET) &&       \
          (ecc_poke_bank_i == 6'(BANK) || ecc_poke_bank_i == EccPokeAllBanks)) begin      \
        for (int unsigned e = 0; e < $size(MEM); e++) begin                               \
          if (ecc_poke_entry_i == EccPokeAllEntries || ecc_poke_entry_i == e) begin       \
            MEM[e][ecc_poke_bit_i+:2] <= MEM[e][ecc_poke_bit_i+:2] ^ ecc_poke_mask_i;     \
          end                                                                             \
        end                                                                               \
      end                                                                                 \
    end

  for (genvar bank = 0; bank < NumSramBanks; bank++) begin : gen_scratch_poke
    `SMC_ECC_POKE_BANK(EccPokeScratch, bank, u_mems.gen_scratch_rams[bank].u_mem.u_mem.mem)
  end
  for (genvar bank = 0; bank < NumDcacheDataBanks; bank++) begin : gen_dcache_data_poke
    `SMC_ECC_POKE_BANK(EccPokeDcacheData, bank,
                       u_mems.gen_dcache_data_rams[bank].u_dcache_data_arrays.u_mem.mem)
  end
  for (genvar bank = 0; bank < NumDcacheTagBanks; bank++) begin : gen_dcache_tag_poke
    `SMC_ECC_POKE_BANK(EccPokeDcacheTag, bank,
                       u_mems.gen_dcache_tag_rams[bank].u_dcache_tag_array.u_mem.mem)
  end
  for (genvar bank = 0; bank < NumIcacheDataBanks; bank++) begin : gen_icache_data_poke
    `SMC_ECC_POKE_BANK(EccPokeIcacheData, bank,
                       u_mems.gen_icache_data_rams[bank].u_icache_data_arrays.u_mem.mem)
  end
  for (genvar bank = 0; bank < NumIcacheTagBanks; bank++) begin : gen_icache_tag_poke
    `SMC_ECC_POKE_BANK(EccPokeIcacheTag, bank,
                       u_mems.gen_icache_tag_rams[bank].u_icache_tag_array.u_mem.mem)
  end
  `SMC_ECC_POKE_BANK(EccPokeRom, 0, u_mems.u_rom_mem.u_mem.mem)
  `undef SMC_ECC_POKE_BANK
`endif

  // ------------------------------------------------------------------
  // Observability counters / FW mailbox
  // ------------------------------------------------------------------
  always_ff @(posedge clk_i or negedge rst_ni) begin
    if (!rst_ni) begin
      rom_read_count_q <= '0;
      scratch_ram_read_count_q <= '0;
      scratch_ram_write_count_q <= '0;
      scratch_ram_bank_read_count_q <= '0;
      dcache_data_write_count_q <= '0;
      fw_mailbox_q <= '0;
      fw_mailbox_valid_q <= 1'b0;
    end else begin
      if (rom_req_i.en && !rom_req_i.wmode) begin
        rom_read_count_q <= rom_read_count_q + 32'd1;
      end
      for (int unsigned bank = 0; bank < NumSramBanks; bank++) begin
        if (scratch_ram_req_i[bank].en && scratch_ram_req_i[bank].wmode) begin
          scratch_ram_write_count_q <= scratch_ram_write_count_q + 32'd1;
        end else if (scratch_ram_req_i[bank].en) begin
          scratch_ram_read_count_q <= scratch_ram_read_count_q + 32'd1;
          scratch_ram_bank_read_count_q[bank] <= scratch_ram_bank_read_count_q[bank] + 32'd1;
        end
      end
      for (int unsigned bank = 0; bank < NumDcacheDataBanks; bank++) begin
        if (l1_dcache_data_req_i[bank].en && l1_dcache_data_req_i[bank].wmode) begin
          dcache_data_write_count_q <= dcache_data_write_count_q + 32'd1;
        end
      end
      if (magic_hit_scratch || magic_hit_dcache) begin
        fw_mailbox_q <= FwMagic;
        fw_mailbox_valid_q <= 1'b1;
      end
    end
  end

  always_comb begin
    magic_hit_scratch = 1'b0;
    for (int unsigned bank = 0; bank < NumSramBanks; bank++) begin
      if (scratch_ram_req_i[bank].en && scratch_ram_req_i[bank].wmode &&
                    scratch_ram_req_i[bank].wdata[31:0] == FwMagic) begin
        magic_hit_scratch = 1'b1;
      end
    end
  end

  always_comb begin
    magic_hit_dcache = 1'b0;
    for (int unsigned bank = 0; bank < NumDcacheDataBanks; bank++) begin
      if (l1_dcache_data_req_i[bank].en && l1_dcache_data_req_i[bank].wmode) begin
        for (int unsigned bit_base = 0; bit_base + 32 <= 144; bit_base += 8) begin
          if (l1_dcache_data_req_i[bank].wdata[bit_base+:32] == FwMagic) begin
            magic_hit_dcache = 1'b1;
          end
        end
      end
    end
  end

  // ------------------------------------------------------------------
  // Time-zero image load into the macro arrays (SEP backdoor posture).
  // MemInitFile is "" on the prim_* macros; images are written straight
  // into the public `mem` arrays.
  // ------------------------------------------------------------------
  initial begin : backdoor_rom_load
    string rom_path;
    int    rom_fd;
    // After OCAH4CORECluster_rom_ext's #0.1 plusarg load, so +smc_rom_hex
    // can override the default +rom_hex image.
    #0.2;
    if ($value$plusargs(
            "smc_rom_hex=%s", rom_path
        ) || $value$plusargs(
            "rom_hex=%s", rom_path
        )) begin
      rom_fd = $fopen(rom_path, "r");
      if (rom_fd != 0) begin
        $fclose(rom_fd);
        $readmemh(rom_path, u_mems.u_rom_mem.u_mem.mem);
        $display("[smc_cpu_mem_dv] backdoor ROM %s", rom_path);
      end else begin
        $display("[smc_cpu_mem_dv] WARN: missing ROM %s", rom_path);
      end
    end
  end

  for (genvar bank = 0; bank < NumSramBanks; bank++) begin : gen_scratch_load
    initial begin : backdoor_scratch_load
      string scratch_path;
      int    scratch_fd;
      int    word_i;
      int    offset_i;
      int    bank_i;
      int    entry_i;
      int    loaded_words;
      int    file_words;
      logic [Smc4coreScratchRamDataWidth-1:0] scan_word;
      logic [Smc4coreScratchRamDataWidth-1:0] linear_mem [0:MaxLinearWords-1];

      // A four-state simulator leaves every entry X until something writes
      // it, and a sub-word store merges that X into the codeword, so a reader
      // of the entry sees X where Verilator's randomised array gives it a
      // value. The all-zero word is a valid codeword; every entry starts as
      // one, including the three quarters above the image staging cap.
      for (int unsigned e = 0; e < ScratchWords; e++) begin
        u_mems.gen_scratch_rams[bank].u_mem.u_mem.mem[e] = '0;
      end

      #0.2;
      if ($value$plusargs("smc_scratch_ram_hex=%s", scratch_path)) begin
        scratch_fd = $fopen(scratch_path, "r");
        if (scratch_fd != 0) begin
          $fclose(scratch_fd);
          for (int unsigned i = 0; i < MaxLinearWords; i++) begin
            linear_mem[i] = '0;
          end
          $readmemh(scratch_path, linear_mem);
          loaded_words = 0;
          for (word_i = 0; word_i < int'(MaxLinearWords); word_i++) begin
            offset_i = word_i * int'(BytesPerEntry);
            bank_i   = int'(smc_scratch_map_pkg::smc_scratch_bank(unsigned'(offset_i)));
            entry_i  = int'(smc_scratch_map_pkg::smc_scratch_entry(unsigned'(offset_i)));
            if (bank_i == bank && entry_i < int'(ScratchWords) && linear_mem[word_i] !== 'x) begin
              u_mems.gen_scratch_rams[bank].u_mem.u_mem.mem[entry_i] = linear_mem[word_i];
              if (linear_mem[word_i] != '0) begin
                loaded_words++;
              end
            end
          end
          // Per-bank count. A bank that loaded nothing while the file holds
          // data for it means the stripe filter above is wrong; every bank
          // loading its share while an AXI read at the matching address
          // returns other data means the DUT decodes the address differently
          // from this model.
          $display("[smc_cpu_mem_dv] scratch bank %0d loaded %0d nonzero words", bank,
                   loaded_words);
          if (bank == 0) begin
            // Count the words the file actually holds, so an image longer than
            // the staging array is reported instead of silently truncated. A
            // truncated image boots into whatever its tail happened to be,
            // which is far harder to diagnose than a loud line here.
            file_words = 0;
            scratch_fd = $fopen(scratch_path, "r");
            while (!$feof(
                scratch_fd
            )) begin
              if ($fscanf(scratch_fd, "%h", scan_word) == 1) begin
                file_words++;
              end else begin
                void'($fgetc(scratch_fd));
              end
            end
            $fclose(scratch_fd);
            if (file_words > int'(MaxLinearWords)) begin
              $error({"[smc_cpu_mem_dv] scratch image %s holds %0d words but the ",
                      "backdoor stages only %0d -- the image is TRUNCATED and the CPU will ",
                      "fetch whatever the cut left behind. Raise MaxLinearWords."}, scratch_path,
                       file_words, MaxLinearWords);
            end
            $display({"[smc_cpu_mem_dv] stripe params BankStripeBytes=%0d ",
                      "BytesPerEntry=%0d BanksPerGroup=%0d GroupBytes=%0d ",
                      "NumSramBanks=%0d ScratchWords=%0d"}, BankStripeBytes, BytesPerEntry,
                       BanksPerGroup, GroupBytes, NumSramBanks, ScratchWords);
            $display(
                "[smc_cpu_mem_dv] stripe-loaded scratch %s (%0d words in file, bank0 nonzero=%0d)",
                scratch_path, file_words, loaded_words);
          end
        end else if (bank == 0) begin
          $display("[smc_cpu_mem_dv] WARN: missing scratch %s", scratch_path);
        end
      end
    end
  end

endmodule
